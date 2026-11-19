package io.temporal.tempo;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Runtime settings that Activities read, kept in step with Tempo control panel by follow(). */
public final class Settings {
    private static final Map<String, String> VALUES = new ConcurrentHashMap<>(Map.of(
            "payment_failure_rate", "0.4", "activity_duration", "1.1", "ship_fails", "false",
            "workflow_cache_size", "1000"));
    private static final Pattern PAIR = Pattern.compile("\"(\\w+)\"\\s*:\\s*([\\w.]+)");

    private Settings() {
    }

    public static double paymentFailureRate() {
        return Double.parseDouble(VALUES.get("payment_failure_rate"));
    }

    public static double activityDuration() {
        return Double.parseDouble(VALUES.get("activity_duration"));
    }

    public static boolean shipFails() {
        return Boolean.parseBoolean(VALUES.get("ship_fails"));
    }

    public static int workflowCacheSize() {
        return Integer.parseInt(VALUES.get("workflow_cache_size"));
    }

    private static final HttpClient HTTP = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();

    private static void read(String url) throws Exception {
        String body = HTTP.send(HttpRequest.newBuilder(URI.create(url)).build(),
                HttpResponse.BodyHandlers.ofString()).body();
        Matcher m = PAIR.matcher(body);
        while (m.find()) {
            VALUES.computeIfPresent(m.group(1), (k, old) -> m.group(2));
        }
    }

    /** Read the settings once, before the Worker starts: the Workflow cache size is only read then. */
    public static void load(String url) {
        for (int i = 0; i < 20; i++) {
            try {
                read(url);
                return;
            } catch (Exception e) {
                try {
                    Thread.sleep(250); // the app may still be starting
                } catch (InterruptedException stop) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }
    }

    public static void follow(String url) {
        Thread.ofVirtual().start(() -> {
            while (true) {
                try {
                    read(url);
                    Thread.sleep(250);
                } catch (InterruptedException e) {
                    return;
                } catch (Exception e) {
                    // unreachable or bad JSON: keep the last good values
                }
            }
        });
    }

    /** Stands in for a call to another system: takes as long as the Activity duration knob says. */
    public static void work() {
        try {
            Thread.sleep((long) (activityDuration() * 1000));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
