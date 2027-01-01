/* Starts a program for niri: niri-spawner <soft> <hard> <program> [argument]...
 *
 * niri used to fork itself for this, twice. That copies the page tables of a
 * large process: 100 ms at 730 MB. This program is tiny, and niri can start it
 * without a copy (posix_spawn). See niri-fast-spawn.patch.
 *
 * It writes the program's PID to stdout and stays until stdin is closed, so
 * that niri can put both into a systemd scope that is certain not to be empty.
 * The numbers are niri's original limit of open files, 0 0 to leave it. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <unistd.h>

int main(int count, char **words)
{
    if (count < 4)
        return 2;
    struct rlimit files = { strtoull(words[1], NULL, 10), strtoull(words[2], NULL, 10) };

    pid_t program = fork();
    if (program < 0) {
        perror("niri-spawner: fork");
        return 1;
    }
    if (program == 0) {
        int errors = fcntl(STDERR_FILENO, F_DUPFD_CLOEXEC, 3);
        int null = open("/dev/null", O_RDWR | O_CLOEXEC);
        if (null < 0)
            _exit(1);
        dup2(null, STDIN_FILENO);
        dup2(null, STDOUT_FILENO);
        dup2(null, STDERR_FILENO);

        sigset_t none;
        sigemptyset(&none);
        sigprocmask(SIG_SETMASK, &none, NULL);
        if (files.rlim_max != 0)
            setrlimit(RLIMIT_NOFILE, &files);

        execvp(words[3], words + 3);
        dprintf(errors, "error spawning %s: %s\n", words[3], strerror(errno));
        _exit(127);
    }

    if (write(STDOUT_FILENO, &program, sizeof program) != sizeof program)
        return 1;
    char byte;
    while (read(STDIN_FILENO, &byte, 1) < 0 && errno == EINTR)
        ;
    return 0;
}
