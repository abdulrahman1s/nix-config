import android.content.ComponentName;
import android.content.Context;
import android.graphics.Bitmap;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSession;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONObject;

/**
 * Runs inside Android, started by media.py: prints what is playing, one JSON object a line, and
 * reads what to do with it. Android tells only programs with its root about the media of all apps.
 */
public final class DesktopMedia {
    private static final int COVER = 320;

    private final Map<MediaSession.Token, MediaController> controllers = new HashMap<>();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final PrintStream out = System.out;
    private final Runnable report = this::report;
    private final Context context;
    private MediaController current;
    private Bitmap sentCover;

    private DesktopMedia(Context context) {
        this.context = context;
    }

    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        Class<?> activityThread = Class.forName("android.app.ActivityThread");
        // What Android does for the programs it starts itself.
        activityThread.getMethod("initializeMainlineModules").invoke(null);
        Object thread = activityThread.getMethod("systemMain").invoke(null);
        Context context = (Context) activityThread.getMethod("getSystemContext").invoke(thread);

        new DesktopMedia(context).start();
        Looper.loop();
    }

    private void start() {
        MediaSessionManager manager = context.getSystemService(MediaSessionManager.class);
        manager.addOnActiveSessionsChangedListener(this::watch, (ComponentName) null, handler);
        watch(manager.getActiveSessions(null));

        new Thread(() -> {
            try (BufferedReader in = new BufferedReader(new InputStreamReader(System.in))) {
                for (String line; (line = in.readLine()) != null; ) {
                    String[] words = line.split(" ");
                    handler.post(() -> command(words));
                }
            } catch (Exception e) {
                System.err.println(e);
            }
            System.exit(0);
        }).start();
    }

    private void watch(List<MediaController> sessions) {
        List<MediaSession.Token> tokens = new ArrayList<>();
        for (MediaController session : sessions) {
            tokens.add(session.getSessionToken());
            if (!controllers.containsKey(session.getSessionToken())) {
                session.registerCallback(new MediaController.Callback() {
                    @Override public void onPlaybackStateChanged(PlaybackState state) { changed(); }
                    @Override public void onMetadataChanged(MediaMetadata metadata) { changed(); }
                }, handler);
                controllers.put(session.getSessionToken(), session);
            }
        }
        controllers.keySet().retainAll(tokens);

        // Android puts the session that its media keys would control first.
        current = null;
        for (MediaSession.Token token : tokens) {
            MediaController session = controllers.get(token);
            if (current == null || (playing(session) && !playing(current))) {
                current = session;
            }
        }
        changed();
    }

    private static boolean playing(MediaController session) {
        PlaybackState state = session.getPlaybackState();
        return state != null && (state.getState() == PlaybackState.STATE_PLAYING
            || state.getState() == PlaybackState.STATE_BUFFERING);
    }

    /** Apps change several things at once: one report for all of them. */
    private void changed() {
        handler.removeCallbacks(report);
        handler.postDelayed(report, 50);
    }

    private void report() {
        // Something else may have started to play without a change in the list.
        if (current == null || !playing(current)) {
            for (MediaController session : controllers.values()) {
                if (playing(session)) {
                    current = session;
                }
            }
        }
        try {
            JSONObject line = new JSONObject();
            MediaMetadata data = current == null ? null : current.getMetadata();
            PlaybackState state = current == null ? null : current.getPlaybackState();
            if (data != null && state != null && state.getState() != PlaybackState.STATE_NONE) {
                String title = text(data, MediaMetadata.METADATA_KEY_TITLE, MediaMetadata.METADATA_KEY_DISPLAY_TITLE);
                line.put("package", current.getPackageName());
                line.put("app", label(current.getPackageName()));
                line.put("title", title);
                line.put("artist", text(data, MediaMetadata.METADATA_KEY_ARTIST,
                    MediaMetadata.METADATA_KEY_ALBUM_ARTIST, MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE));
                line.put("album", text(data, MediaMetadata.METADATA_KEY_ALBUM));
                line.put("length", Math.max(0, data.getLong(MediaMetadata.METADATA_KEY_DURATION)));
                line.put("playing", playing(current));
                line.put("position", position(state));
                line.put("speed", state.getState() == PlaybackState.STATE_PLAYING ? state.getPlaybackSpeed() : 0);
                line.put("actions", state.getActions());

                Bitmap cover = cover(data);
                line.put("cover", cover != null);
                if (cover != null && (sentCover == null || !cover.sameAs(sentCover))) {
                    line.put("width", cover.getWidth());
                    line.put("height", cover.getHeight());
                    line.put("pixels", pixels(cover));
                }
                sentCover = cover;
            } else {
                sentCover = null;
            }
            out.println(line);
            if (out.checkError()) {
                System.exit(0);
            }
        } catch (Exception e) {
            System.err.println(e);
        }
    }

    private static long position(PlaybackState state) {
        long position = state.getPosition();
        if (state.getState() == PlaybackState.STATE_PLAYING && state.getLastPositionUpdateTime() > 0) {
            position += (long) ((SystemClock.elapsedRealtime() - state.getLastPositionUpdateTime()) * state.getPlaybackSpeed());
        }
        return Math.max(0, position);
    }

    private static String text(MediaMetadata data, String... keys) {
        for (String key : keys) {
            CharSequence value = data.getText(key);
            if (value != null && value.length() > 0) {
                return value.toString();
            }
        }
        return "";
    }

    private String label(String name) {
        try {
            return context.getPackageManager().getApplicationInfo(name, 0)
                .loadLabel(context.getPackageManager()).toString();
        } catch (Exception e) {
            return name;
        }
    }

    private static Bitmap cover(MediaMetadata data) {
        for (String key : new String[] {MediaMetadata.METADATA_KEY_ALBUM_ART, MediaMetadata.METADATA_KEY_ART,
                MediaMetadata.METADATA_KEY_DISPLAY_ICON}) {
            Bitmap cover = data.getBitmap(key);
            if (cover == null) {
                continue;
            }
            float scale = Math.min(1, (float) COVER / Math.max(cover.getWidth(), cover.getHeight()));
            Bitmap plain = cover.copy(Bitmap.Config.ARGB_8888, false); // from the graphics card, if it is there
            return Bitmap.createScaledBitmap(plain, Math.max(1, Math.round(cover.getWidth() * scale)),
                Math.max(1, Math.round(cover.getHeight() * scale)), true);
        }
        return null;
    }

    /** Plain colours instead of a picture file: the desktop decodes nothing that comes from here. */
    private static String pixels(Bitmap cover) {
        int[] colours = new int[cover.getWidth() * cover.getHeight()];
        cover.getPixels(colours, 0, cover.getWidth(), 0, 0, cover.getWidth(), cover.getHeight());
        byte[] bytes = new byte[colours.length * 3];
        for (int i = 0; i < colours.length; i++) {
            bytes[i * 3] = (byte) (colours[i] >> 16);
            bytes[i * 3 + 1] = (byte) (colours[i] >> 8);
            bytes[i * 3 + 2] = (byte) colours[i];
        }
        return Base64.encodeToString(bytes, Base64.NO_WRAP);
    }

    private void command(String[] words) {
        if (words[0].equals("report")) {
            changed();
        }
        if (current == null) {
            return;
        }
        MediaController.TransportControls controls = current.getTransportControls();
        switch (words[0]) {
            case "play": controls.play(); break;
            case "pause": controls.pause(); break;
            case "stop": controls.stop(); break;
            case "next": controls.skipToNext(); break;
            case "previous": controls.skipToPrevious(); break;
            case "seek": controls.seekTo(Long.parseLong(words[1])); break;
            default: break;
        }
    }
}
