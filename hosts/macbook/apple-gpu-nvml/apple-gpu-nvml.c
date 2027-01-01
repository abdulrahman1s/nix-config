// Shows the GPU of an Apple Silicon Mac to programs that only know NVIDIA's.
//
// Noctalia, Mission Center and nvtop have no code for Aurora's driver, but all
// of them load NVIDIA's monitoring library, libnvidia-ml.so.1, when it exists.
// This is a library of that name which answers with the numbers of the Apple
// GPU. Only these programs get it: see apple-gpu-nvml.nix.
//
// What the kernel does not tell (power, encoder, fan) is "not supported", never
// an invented number. The PCI address is invented, as the GPU is not on a PCI
// bus: Mission Center refuses GPUs without one.

#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define EXPORT __attribute__((visibility("default")))
#define PCI_ADDRESS "0000:ff:00.0"
#define VENDOR_ID 0x106b // Apple, as Vulkan reports it

enum {
  SUCCESS = 0,
  INVALID_ARGUMENT = 2,
  NOT_SUPPORTED = 3,
  NOT_FOUND = 6,
  INSUFFICIENT_SIZE = 7,
};

typedef unsigned long long u64;
typedef void *Device;

typedef struct {
  char busIdLegacy[16];
  unsigned domain, bus, device, pciDeviceId, pciSubSystemId;
  char busId[32];
} PciInfo;

typedef struct { unsigned gpu, memory; } Utilization;
typedef struct { u64 total, free, used; } Memory;
typedef struct { unsigned version; u64 total, reserved, free, used; } MemoryV2;
typedef struct { unsigned pid; u64 memory; } ProcessV1;
typedef struct { unsigned pid; u64 memory; unsigned gpuInstance, computeInstance; } ProcessV2;
typedef struct { unsigned pid; u64 timeStamp; unsigned sm, mem, enc, dec; } ProcessUtilization;

// ---------------------------------------------------------------- the GPU

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static char gpuDir[64];      // /sys/class/drm/cardN/device
static char gpuNode[32];     // /dev/dri/renderDN, usable without being the desktop
static char gpuName[64];
static unsigned gpuDeviceId; // the chip, such as 0x6040

static bool readFile(const char *path, char *out, size_t size) {
  int fd = syscall(SYS_openat, AT_FDCWD, path, O_RDONLY | O_CLOEXEC);
  if (fd < 0)
    return false;
  size_t used = 0;
  ssize_t n;
  while (used < size - 1 && (n = read(fd, out + used, size - 1 - used)) > 0)
    used += n;
  close(fd);
  out[used] = 0;
  return used > 0;
}

// The number after `key` at the start of a line.
static bool field(const char *text, const char *key, u64 *value) {
  size_t length = strlen(key);
  for (const char *line = text; line; line = strchr(line, '\n')) {
    line += *line == '\n';
    if (strncmp(line, key, length))
      continue;
    line += length;
    while (*line == ' ' || *line == '\t' || *line == ':')
      line++;
    if (!isdigit((unsigned char)*line))
      return false;
    *value = strtoull(line, NULL, 10);
    return true;
  }
  return false;
}

static bool gpuFile(const char *name, char *out, size_t size) {
  char path[128];
  snprintf(path, sizeof path, "%s/%s", gpuDir, name);
  return readFile(path, out, size);
}

static bool findGpu(void) {
  if (gpuDir[0])
    return true;
  char text[2048];
  for (int i = 0; i < 8; i++) {
    char dir[sizeof gpuDir];
    snprintf(dir, sizeof dir, "/sys/class/drm/card%d/device", i);
    char path[128];
    snprintf(path, sizeof path, "%s/agx_stats", dir);
    if (access(path, R_OK))
      continue;
    strcpy(gpuDir, dir);
    for (int j = 128; j < 136 && !gpuNode[0]; j++) {
      snprintf(path, sizeof path, "%s/drm/renderD%d", dir, j);
      if (!access(path, F_OK))
        snprintf(gpuNode, sizeof gpuNode, "/dev/dri/renderD%d", j);
    }
    break;
  }
  if (!gpuDir[0])
    return false;

  const char *chip;
  if (gpuFile("uevent", text, sizeof text) && (chip = strstr(text, "apple,agx-t")))
    gpuDeviceId = strtoul(chip + strlen("apple,agx-t"), NULL, 16);

  // "Apple MacBook Pro (14-inch, M4 Pro)"
  strcpy(gpuName, "Apple GPU");
  if (readFile("/proc/device-tree/model", text, sizeof text)) {
    char *start = strrchr(text, '(');
    char *end = start ? strchr(start, ')') : NULL;
    if (end) {
      *end = 0;
      for (char *comma; (comma = strstr(start, ", "));)
        start = comma + 1;
      snprintf(gpuName, sizeof gpuName, "Apple %.48s", start + 1);
    }
  }
  return true;
}

static u64 now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1000000000ull + t.tv_nsec;
}

// ------------------------------------------------- programs using the GPU

// The kernel counts the GPU time of each open connection ("client") to the
// driver. Only those of the user's own programs are readable.
typedef struct {
  unsigned pid, fd;
  u64 id, render, compute, memory;
  unsigned percent;
} Client;

#define MAX_CLIENTS 512
#define INTERVAL 500000000ull      // measure over at least this time
#define SEARCH_INTERVAL 5000000000ull // look for new programs this often

static Client clients[MAX_CLIENTS];
static int clientCount;
static u64 sampledAt, searchedAt;
static unsigned clientsPercent, clientsClock;

static bool readClient(Client *c) {
  char path[64], text[4096];
  snprintf(path, sizeof path, "/proc/%u/fdinfo/%u", c->pid, c->fd);
  if (!readFile(path, text, sizeof text) || !strstr(text, "aurora-agx"))
    return false;
  if (!field(text, "drm-client-id", &c->id))
    return false;
  c->render = c->compute = c->memory = 0;
  field(text, "drm-engine-render", &c->render);
  field(text, "drm-engine-compute", &c->compute);
  if (field(text, "drm-resident-system", &c->memory))
    c->memory *= 1024;
  u64 clock;
  if (field(text, "drm-curfreq-render", &clock) && clock / 1000000 > clientsClock)
    clientsClock = clock / 1000000;
  return true;
}

static void addClient(Client *list, int *count, Client c) {
  if (*count == MAX_CLIENTS || !readClient(&c))
    return;
  for (int i = 0; i < *count; i++)
    if (list[i].id == c.id)
      return; // the same connection, opened twice or inherited
  list[(*count)++] = c;
}

static void findClients(Client *list, int *count) {
  DIR *proc = opendir("/proc");
  if (!proc)
    return;
  for (struct dirent *p; (p = readdir(proc));) {
    if (!isdigit((unsigned char)p->d_name[0]))
      continue;
    char path[300];
    snprintf(path, sizeof path, "/proc/%s/fd", p->d_name);
    DIR *fds = opendir(path);
    if (!fds)
      continue;
    for (struct dirent *f; (f = readdir(fds));) {
      char target[32];
      ssize_t n = readlinkat(dirfd(fds), f->d_name, target, sizeof target - 1);
      if (n < 9 || strncmp(target, "/dev/dri/", 9))
        continue;
      addClient(list, count, (Client){.pid = atoi(p->d_name), .fd = atoi(f->d_name)});
    }
    closedir(fds);
  }
  closedir(proc);
}

static unsigned share(u64 before, u64 after, u64 elapsed) {
  if (after <= before || !elapsed)
    return 0;
  u64 percent = ((after - before) * 100 + elapsed / 2) / elapsed;
  return percent > 100 ? 100 : percent;
}

static void sampleClients(void) {
  u64 time = now();
  if (sampledAt && time - sampledAt < INTERVAL)
    return;

  static Client next[MAX_CLIENTS];
  int count = 0;
  clientsClock = 0;
  if (!searchedAt || time - searchedAt >= SEARCH_INTERVAL) {
    findClients(next, &count);
    searchedAt = time;
  } else {
    for (int i = 0; i < clientCount; i++)
      addClient(next, &count, clients[i]);
  }

  u64 elapsed = sampledAt ? time - sampledAt : 0;
  u64 render = 0, compute = 0;
  for (int i = 0; i < count; i++) {
    next[i].percent = 0;
    for (int j = 0; j < clientCount; j++) {
      const Client *old = &clients[j];
      if (old->id != next[i].id)
        continue;
      u64 r = next[i].render > old->render ? next[i].render - old->render : 0;
      u64 c = next[i].compute > old->compute ? next[i].compute - old->compute : 0;
      next[i].percent = share(0, r > c ? r : c, elapsed);
      render += r;
      compute += c;
      break;
    }
  }
  clientsPercent = share(0, render > compute ? render : compute, elapsed);
  memcpy(clients, next, count * sizeof *clients);
  clientCount = count;
  sampledAt = time;
}

// The driver's own figure also covers programs of other users, such as Brave,
// but describes a short moment and is often missing: a few are averaged.
static unsigned driverPercent(void) {
  static unsigned recent[4];
  static unsigned next;
  static u64 readAt;
  u64 time = now();
  if (!readAt || time - readAt >= INTERVAL) {
    char text[2048];
    u64 percent = 0;
    if (gpuFile("agx_stats", text, sizeof text))
      if (!field(text, "util_device_percent", &percent))
        percent = recent[(next + 3) % 4];
    recent[next] = percent > 100 ? 100 : percent;
    next = (next + 1) % 4;
    readAt = time;
  }
  return (recent[0] + recent[1] + recent[2] + recent[3] + 2) / 4;
}

// -------------------------------------------------------- NVIDIA's names

#define UNSUPPORTED(name) \
  EXPORT int name(void) { return NOT_SUPPORTED; }
#define ALIAS(name, target) \
  EXPORT __typeof__(target) name __attribute__((alias(#target)))

EXPORT int nvmlInit_v2(void) {
  pthread_mutex_lock(&lock);
  bool found = findGpu();
  pthread_mutex_unlock(&lock);
  return found ? SUCCESS : NOT_FOUND;
}
ALIAS(nvmlInit, nvmlInit_v2);

EXPORT int nvmlShutdown(void) { return SUCCESS; }

EXPORT const char *nvmlErrorString(int code) {
  switch (code) {
  case SUCCESS: return "Success";
  case NOT_SUPPORTED: return "Not Supported";
  case NOT_FOUND: return "No Apple GPU found";
  default: return "Error";
  }
}

EXPORT int nvmlDeviceGetCount_v2(unsigned *count) {
  *count = gpuDir[0] ? 1 : 0;
  return SUCCESS;
}
ALIAS(nvmlDeviceGetCount, nvmlDeviceGetCount_v2);

EXPORT int nvmlDeviceGetHandleByIndex_v2(unsigned index, Device *device) {
  if (index || !gpuDir[0])
    return INVALID_ARGUMENT;
  *device = gpuDir;
  return SUCCESS;
}
ALIAS(nvmlDeviceGetHandleByIndex, nvmlDeviceGetHandleByIndex_v2);

EXPORT int nvmlDeviceGetName(Device device, char *name, unsigned length) {
  (void)device;
  if (strlen(gpuName) >= length)
    return INSUFFICIENT_SIZE;
  strcpy(name, gpuName);
  return SUCCESS;
}

EXPORT int nvmlDeviceGetPciInfo_v3(Device device, PciInfo *info) {
  (void)device;
  memset(info, 0, sizeof *info);
  strcpy(info->busIdLegacy, PCI_ADDRESS);
  strcpy(info->busId, "0000" PCI_ADDRESS);
  info->bus = 0xff;
  info->pciDeviceId = gpuDeviceId << 16 | VENDOR_ID;
  return SUCCESS;
}
ALIAS(nvmlDeviceGetPciInfo_v2, nvmlDeviceGetPciInfo_v3);
ALIAS(nvmlDeviceGetPciInfo, nvmlDeviceGetPciInfo_v3);

EXPORT int nvmlDeviceGetBusType(Device device, unsigned *type) {
  (void)device;
  *type = 0; // unknown, so that no PCI Express speed is shown
  return SUCCESS;
}

EXPORT int nvmlDeviceGetUtilizationRates(Device device, Utilization *rates) {
  (void)device;
  pthread_mutex_lock(&lock);
  sampleClients();
  unsigned driver = driverPercent();
  rates->gpu = driver > clientsPercent ? driver : clientsPercent;
  rates->memory = 0;
  pthread_mutex_unlock(&lock);
  return SUCCESS;
}

// The GPU has no memory of its own: `limit` is how much of the computer's
// memory it may use.
static bool gpuMemory(u64 *total, u64 *used) {
  char text[2048];
  if (!gpuFile("gpu_memory", text, sizeof text) || !field(text, "limit", total) ||
      !field(text, "user_committed", used) || !*total)
    return false;
  if (*used > *total)
    *used = *total;
  return true;
}

EXPORT int nvmlDeviceGetMemoryInfo(Device device, Memory *memory) {
  (void)device;
  if (!gpuMemory(&memory->total, &memory->used))
    return NOT_SUPPORTED;
  memory->free = memory->total - memory->used;
  return SUCCESS;
}

EXPORT int nvmlDeviceGetMemoryInfo_v2(Device device, MemoryV2 *memory) {
  (void)device;
  if (!gpuMemory(&memory->total, &memory->used))
    return NOT_SUPPORTED;
  memory->reserved = 0;
  memory->free = memory->total - memory->used;
  return SUCCESS;
}

EXPORT int nvmlDeviceGetClockInfo(Device device, unsigned type, unsigned *mhz) {
  (void)device;
  if (type > 1) // graphics and "SM" are the same here; memory is unknown
    return NOT_SUPPORTED;
  char text[2048];
  u64 hz = 0;
  if (!gpuFile("agx_stats", text, sizeof text) || !field(text, "achieved_frequency_hz", &hz))
    return NOT_SUPPORTED;
  *mhz = hz / 1000000;
  return SUCCESS;
}

EXPORT int nvmlDeviceGetMaxClockInfo(Device device, unsigned type, unsigned *mhz) {
  (void)device;
  if (type > 1)
    return NOT_SUPPORTED;
  static unsigned max;
  pthread_mutex_lock(&lock);
  sampleClients();
  for (int i = 0; i < clientCount && !max; i++) {
    char path[64], text[4096];
    u64 hz;
    snprintf(path, sizeof path, "/proc/%u/fdinfo/%u", clients[i].pid, clients[i].fd);
    if (readFile(path, text, sizeof text) && field(text, "drm-maxfreq-render", &hz))
      max = hz / 1000000;
  }
  *mhz = max;
  pthread_mutex_unlock(&lock);
  return *mhz ? SUCCESS : NOT_SUPPORTED;
}

// The hottest of the GPU's sensors, which are found once.
EXPORT int nvmlDeviceGetTemperature(Device device, unsigned sensor, unsigned *celsius) {
  (void)device;
  if (sensor)
    return NOT_SUPPORTED;
  static char inputs[64][64];
  static int count = -1;
  char path[320], text[128];
  pthread_mutex_lock(&lock);
  if (count < 0) {
    count = 0;
    for (int i = 0; i < 32; i++) {
      snprintf(path, sizeof path, "/sys/class/hwmon/hwmon%d/name", i);
      if (!readFile(path, text, sizeof text) || strncmp(text, "macsmc", 6))
        continue;
      for (int j = 1; j < 512 && count < 64; j++) {
        snprintf(path, sizeof path, "/sys/class/hwmon/hwmon%d/temp%d_label", i, j);
        if (readFile(path, text, sizeof text) && !strncmp(text, "GPU ", 4))
          snprintf(inputs[count++], sizeof *inputs, "/sys/class/hwmon/hwmon%d/temp%d_input", i, j);
      }
    }
  }
  long hottest = 0;
  for (int i = 0; i < count; i++)
    if (readFile(inputs[i], text, sizeof text) && atol(text) > hottest)
      hottest = atol(text);
  pthread_mutex_unlock(&lock);
  if (!hottest)
    return NOT_SUPPORTED;
  *celsius = (hottest + 500) / 1000;
  return SUCCESS;
}

// One entry for each program, whatever its number of connections.
typedef struct { unsigned pid, percent; u64 memory; bool compute; } Program;

static int programs(Program *list) {
  sampleClients();
  int count = 0;
  for (int i = 0; i < clientCount; i++) {
    int j = 0;
    while (j < count && list[j].pid != clients[i].pid)
      j++;
    if (j == count)
      list[count++] = (Program){.pid = clients[i].pid};
    list[j].percent += clients[i].percent;
    list[j].memory += clients[i].memory;
    list[j].compute |= clients[i].compute > clients[i].render;
  }
  return count;
}

static int listPrograms(unsigned *count, void *out, bool compute, bool v1) {
  static Program list[MAX_CLIENTS];
  pthread_mutex_lock(&lock);
  int all = programs(list);
  unsigned found = 0;
  for (int i = 0; i < all; i++) {
    if (list[i].compute != compute)
      continue;
    if (out && found < *count) {
      if (v1)
        ((ProcessV1 *)out)[found] = (ProcessV1){list[i].pid, list[i].memory};
      else
        ((ProcessV2 *)out)[found] = (ProcessV2){list[i].pid, list[i].memory, UINT_MAX, UINT_MAX};
    }
    found++;
  }
  pthread_mutex_unlock(&lock);
  bool fits = found <= *count;
  *count = found;
  return fits ? SUCCESS : INSUFFICIENT_SIZE;
}

#define PROCESS_LIST(name, compute, v1) \
  EXPORT int name(Device device, unsigned *count, void *out) { \
    (void)device; \
    return listPrograms(count, out, compute, v1); \
  }
PROCESS_LIST(nvmlDeviceGetGraphicsRunningProcesses_v3, false, false)
PROCESS_LIST(nvmlDeviceGetGraphicsRunningProcesses_v2, false, false)
PROCESS_LIST(nvmlDeviceGetGraphicsRunningProcesses, false, true)
PROCESS_LIST(nvmlDeviceGetComputeRunningProcesses_v3, true, false)
PROCESS_LIST(nvmlDeviceGetComputeRunningProcesses_v2, true, false)
PROCESS_LIST(nvmlDeviceGetComputeRunningProcesses, true, true)

EXPORT int nvmlDeviceGetProcessUtilization(Device device, ProcessUtilization *out, unsigned *count,
                                           u64 since) {
  (void)device;
  (void)since;
  static Program list[MAX_CLIENTS];
  pthread_mutex_lock(&lock);
  unsigned found = programs(list);
  u64 time = now() / 1000;
  bool fits = out && found <= *count;
  for (unsigned i = 0; fits && i < found; i++)
    out[i] = (ProcessUtilization){.pid = list[i].pid, .timeStamp = time,
                                  .sm = list[i].percent > 100 ? 100 : list[i].percent};
  pthread_mutex_unlock(&lock);
  *count = found;
  if (!found)
    return NOT_FOUND;
  return fits ? SUCCESS : INSUFFICIENT_SIZE;
}

UNSUPPORTED(nvmlDeviceGetMaxPcieLinkGeneration)
UNSUPPORTED(nvmlDeviceGetMaxPcieLinkWidth)
UNSUPPORTED(nvmlDeviceGetCurrPcieLinkGeneration)
UNSUPPORTED(nvmlDeviceGetCurrPcieLinkWidth)
UNSUPPORTED(nvmlDeviceGetPcieThroughput)
UNSUPPORTED(nvmlDeviceGetTemperatureThreshold)
UNSUPPORTED(nvmlDeviceGetFanSpeed)
UNSUPPORTED(nvmlDeviceGetPowerUsage)
UNSUPPORTED(nvmlDeviceGetEnforcedPowerLimit)
UNSUPPORTED(nvmlDeviceGetEncoderUtilization)
UNSUPPORTED(nvmlDeviceGetDecoderUtilization)

// ------------------------------------------------- the invented PCI address

// Mission Center reads the vendor of the GPU, and opens its device for the
// OpenGL version, by PCI address. Everything else is opened as usual.
static int openFile(int dir, const char *path, int flags, unsigned mode) {
  if (path && !strcasecmp(path, "/sys/bus/pci/devices/" PCI_ADDRESS "/uevent")) {
    int fd = memfd_create("apple-gpu", MFD_CLOEXEC);
    if (fd < 0)
      return fd;
    dprintf(fd, "PCI_ID=%04X:%04X\n", VENDOR_ID, gpuDeviceId);
    lseek(fd, 0, SEEK_SET);
    return fd;
  }
  if (path && gpuNode[0] && !strcasecmp(path, "/dev/dri/by-path/pci-" PCI_ADDRESS "-card"))
    path = gpuNode;
  return syscall(SYS_openat, dir, path, flags, mode);
}

#define OPEN_BODY(dir) \
  unsigned mode = 0; \
  if (flags & O_CREAT || (flags & O_TMPFILE) == O_TMPFILE) { \
    va_list list; \
    va_start(list, flags); \
    mode = va_arg(list, unsigned); \
    va_end(list); \
  } \
  return openFile(dir, path, flags, mode);

EXPORT int open(const char *path, int flags, ...) { OPEN_BODY(AT_FDCWD) }
EXPORT int open64(const char *path, int flags, ...) { OPEN_BODY(AT_FDCWD) }
