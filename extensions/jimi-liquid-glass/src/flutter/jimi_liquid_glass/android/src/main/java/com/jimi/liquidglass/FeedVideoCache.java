package com.jimi.liquidglass;

import android.content.Context;
import android.os.SystemClock;
import androidx.media3.common.C;
import androidx.media3.database.StandaloneDatabaseProvider;
import androidx.media3.datasource.DataSource;
import androidx.media3.datasource.DataSpec;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.datasource.cache.CacheDataSource;
import androidx.media3.datasource.cache.ContentMetadata;
import androidx.media3.datasource.cache.LeastRecentlyUsedCacheEvictor;
import androidx.media3.datasource.cache.SimpleCache;
import java.io.File;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** Keeps playback spans and bounded warmups in the same app-private cache. */
final class FeedVideoCache {
    private static final long CACHE_BYTES = 80L * 1024 * 1024;
    private static final long PREFETCH_BYTES = 1536L * 1024;
    private static final long PREFETCH_DELAY_MS = 220;
    private static final long PREFETCH_TIMEOUT_MS = 5000;
    // Media3 supports one cache instance per directory. Android owns the app
    // context and disk cache across Flutter engine/Activity recreation.
    private static SimpleCache storage;
    private final Context context;
    private final ScheduledThreadPoolExecutor reader = new ScheduledThreadPoolExecutor(1, job -> {
        Thread thread = new Thread(job, "JIMI-feed-prefetch");
        thread.setDaemon(true);
        return thread;
    });
    private Plan desired;
    private ScheduledFuture<?> pending;
    private volatile String playingKey;

    FeedVideoCache(Context context) {
        this.context = context.getApplicationContext();
        reader.setRemoveOnCancelPolicy(true);
    }

    static boolean validScope(Object scope) {
        return scope instanceof String && ((String) scope).matches("[0-9a-f]{64}");
    }

    // The origin and original/optimized representations stay separate, as do
    // different accounts on the same server. The scope is an opaque hash.
    static String key(String scope, String url) {
        return scope + ':' + url;
    }

    private static synchronized SimpleCache storage(Context context) throws IOException {
        if (storage == null) {
            storage = new SimpleCache(new File(context.getCacheDir(), "oxygen-video-v1"),
                    new LeastRecentlyUsedCacheEvictor(CACHE_BYTES),
                    new StandaloneDatabaseProvider(context));
        }
        storage.checkInitialization();
        return storage;
    }

    private static DefaultHttpDataSource.Factory http(boolean prefetch) {
        return new DefaultHttpDataSource.Factory()
                .setUserAgent("JIMI-Android/FeedVideo")
                .setConnectTimeoutMs(prefetch ? 3500 : 8000)
                .setReadTimeoutMs(prefetch ? 4000 : 12000)
                .setAllowCrossProtocolRedirects(false);
    }

    private static CacheDataSource.Factory factory(SimpleCache cache, String scope, DataSource.Factory upstream) {
        // Do not make the active player wait behind a prefetch write lock.
        return new CacheDataSource.Factory().setCache(cache)
                .setUpstreamDataSourceFactory(upstream)
                .setCacheKeyFactory(spec -> key(scope, spec.uri.toString()))
                .setFlags(CacheDataSource.FLAG_IGNORE_CACHE_ON_ERROR);
    }

    DataSource.Factory playbackSource(String scope) {
        DefaultHttpDataSource.Factory network = http(false);
        if (validScope(scope)) {
            try {
                return factory(storage(context), scope, network);
            } catch (IOException | RuntimeException | LinkageError ignored) {
                // Cache directory or database unavailable. Stream normally.
            }
        }
        return network;
    }

    void playing(String scope, String url) {
        playingKey = validScope(scope) ? key(scope, url) : null;
    }

    boolean prefetch(Object scopeValue, Object urlValues) {
        if (!validScope(scopeValue) || !(urlValues instanceof List<?>)) return false;
        String scope = (String) scopeValue;
        List<?> values = (List<?>) urlValues;
        if (values.size() > 2) return false;
        List<String> urls = new ArrayList<>(values.size());
        for (Object value : values) {
            if (!(value instanceof String) || !FeedVideoPlayer.mediaUrl((String) value)) return false;
            String url = (String) value;
            if (!urls.contains(url)) urls.add(url);
        }
        if (urls.isEmpty()) {
            // An old feed can finish leaving after a different account arrives.
            if (desired != null && desired.scope.equals(scope)) cancel();
            return true;
        }
        if (desired != null && desired.scope.equals(scope) && desired.urls.equals(urls)) return true;
        cancel();
        Plan plan = new Plan(scope, urls);
        desired = plan;
        pending = reader.schedule(() -> warm(plan), PREFETCH_DELAY_MS, TimeUnit.MILLISECONDS);
        return true;
    }

    private void warm(Plan plan) {
        if (plan.cancelled) return;
        try {
            SimpleCache cache = storage(context);
            CacheDataSource.Factory factory = factory(cache, plan.scope, http(true));
            byte[] buffer = new byte[64 * 1024];
            for (String url : plan.urls) {
                if (plan.cancelled) return;
                String cacheKey = key(plan.scope, url);
                if (cacheKey.equals(playingKey)) continue;
                long knownLength = ContentMetadata.getContentLength(cache.getContentMetadata(cacheKey));
                long limit = knownLength == C.LENGTH_UNSET ? PREFETCH_BYTES : Math.min(knownLength, PREFETCH_BYTES);
                if (limit <= 0 || cache.isCached(cacheKey, 0, limit)) continue;
                DataSource source = factory.createDataSource();
                try {
                    long deadline = SystemClock.elapsedRealtime() + PREFETCH_TIMEOUT_MS;
                    source.open(new DataSpec.Builder().setUri(url).setLength(limit).build());
                    long remaining = limit;
                    while (remaining > 0 && !plan.cancelled && !cacheKey.equals(playingKey)
                            && SystemClock.elapsedRealtime() < deadline) {
                        int size = source.read(buffer, 0, (int) Math.min(remaining, buffer.length));
                        if (size <= 0) break;
                        remaining -= size;
                    }
                } catch (IOException | RuntimeException ignored) {
                    // A failed warmup must not block the next URL or playback.
                } finally {
                    try { source.close(); } catch (IOException | RuntimeException ignored) {}
                }
            }
        } catch (IOException | RuntimeException | LinkageError ignored) {
            // Cache setup is optional; the player has its own network fallback.
        }
    }

    private void cancel() {
        if (desired != null) desired.cancelled = true;
        if (pending != null) pending.cancel(false);
        desired = null;
        pending = null;
    }

    void detach() {
        cancel();
        playingKey = null;
        reader.shutdown();
    }

    private static final class Plan {
        final String scope;
        final List<String> urls;
        volatile boolean cancelled;

        Plan(String scope, List<String> urls) {
            this.scope = scope;
            this.urls = urls;
        }
    }
}
