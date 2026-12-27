package com.jimi.updatenative;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
public class SpeechPcmStreamTest {
    static class Buffer implements SpeechPcmStream.Sink {
        int starts, pauses, written, head, closes, capacity = 512;
        final short[] played = new short[512];
        CountDownLatch full = new CountDownLatch(1);
        public int write(short[] data, int start, int count) {
            int size = Math.min(count, capacity + head - written);
            System.arraycopy(data, start, played, written, size);
            written += size;
            if (size == 0) full.countDown();
            return size;
        }
        public void play() { starts++; }
        public void pause() { pauses++; }
        public long head() { return head; }
        public int threshold() { return 128; }
        public void close() { closes++; }
    }

    @Test public void failedGpuAfterFirstBlockDoesNotClickOrPreventCpuRetry() {
        Buffer device = new Buffer();
        SpeechPcmStream stream = new SpeechPcmStream(() -> device);
        int status = stream.verifyBeforePlayback(output -> {
            assertTrue(output.writePcm(new short[]{Short.MAX_VALUE}));
            assertEquals(0, device.starts);
            return -9;
        });
        assertEquals(-9, status);
        assertTrue(LocalAssistantSpeech.canRetryEngine(status, false, stream.written() > 0));
        assertTrue(stream.writePcm(new short[]{12, 25}));
        assertEquals(2, device.written);
        assertEquals(12, device.played[0]);
        assertEquals(1, device.starts);
        stream.close();
    }

    @Test public void normalEosAfterASyllableRetriesUnpublishedTextOnce() {
        Buffer device = new Buffer();
        SpeechPcmStream stream = new SpeechPcmStream(() -> device);
        int[] calls = {0};
        assertEquals(0, stream.verifyBeforePlayback(10, true, (out, retry) -> {
            calls[0]++;
            assertEquals(calls[0] == 2, retry);
            if (calls[0] == 1) assertTrue(out.writePcm(new short[]{200}));
            else {
                assertEquals(0, device.starts);
                short[] second = new short[32];
                java.util.Arrays.fill(second, (short) 99);
                assertTrue(out.writePcm(second));
            }
            return 0;
        }));
        assertEquals(2, calls[0]);
        assertEquals(99, device.played[0]);
        assertEquals(32, stream.accepted());
        stream.close();
    }

    @Test public void persistentEarlyEndDoesNotRetryForeverOrSendFillerToSpeaker() {
        SpeechPcmStream stream = new SpeechPcmStream(() -> { throw new AssertionError("unexpected audio"); });
        int[] calls = {0};
        assertEquals(SpeechTextCoverage.TOO_SHORT, stream.verifyBeforePlayback(9600, true, (out, retry) -> {
            calls[0]++;
            assertTrue(out.writePcm(new short[]{200}));
            assertTrue(out.writePcm(new short[24000]));
            return 0;
        }));
        assertEquals(2, calls[0]);
        stream.close();
    }

    @Test public void longMandarinFloorIgnoresPunctuationNumbersAndAbbreviations() {
        assertEquals(0, SpeechTextCoverage.minimumActiveFrames("好的。JIMI 1234567890! GPU ABCDEFGHIJ"));
        assertEquals(0, SpeechTextCoverage.minimumActiveFrames("嗯。"));
        assertEquals(8 * 960, SpeechTextCoverage.minimumActiveFrames("我们一起去公园散散步。123。"));
        short[] quiet = new short[24000];
        for (int i = 0; i < quiet.length; i++) quiet[i] = (short)((i & 1) == 0 ? -60 : 60);
        assertTrue(SpeechTextCoverage.covers(java.util.Collections.singletonList(quiet), quiet.length, 9600));
        assertFalse(SpeechTextCoverage.covers(java.util.Collections.singletonList(new short[24000]), 24000, 9600));
    }

    @Test public void fourSecondsOfGpuDecoderNoiseTriggersFallbackBeforePublishing() {
        SpeechPcmStream stream = new SpeechPcmStream(() -> { throw new AssertionError("unexpected audio"); });
        short[] noise = new short[1920];
        for (int i = 0; i < noise.length; i++) noise[i] = (short)(i % 9 - 4);
        noise[0] = 57; // A nonzero peak alone must not validate the device.
        int[] calls = {0};
        assertEquals(SpeechTextCoverage.TOO_SHORT, stream.verifyBeforePlayback(0, false, (out, retry) -> {
            calls[0]++;
            assertFalse(retry);
            for (int i = 0; i < 49; i++) assertTrue(out.writePcm(noise));
            assertFalse(out.writePcm(noise));
            return -7;
        }));
        assertEquals(1, calls[0]); // The caller can now resynthesize on CPU.
        assertEquals(0, stream.accepted());
        stream.close();
    }

    @Test public void verifiedPhrasePublishesEveryReusedJniBlockExactlyOnce() {
        Buffer device = new Buffer();
        SpeechPcmStream stream = new SpeechPcmStream(() -> device);
        int status = stream.verifyBeforePlayback(output -> {
            short[] reused = {2};
            assertTrue(output.writePcm(reused));
            reused[0] = 5;
            assertTrue(output.writePcm(reused));
            assertEquals(0, device.written);
            return 0;
        });
        assertEquals(0, status);
        assertTrue(stream.writePcm(new short[]{7}));
        assertEquals(3, device.written);
        assertArrayEquals(new short[]{2, 5, 7}, java.util.Arrays.copyOf(device.played, 3));
        assertEquals(1, device.starts);
        stream.close();
    }

    @Test public void emptyOversizedOrCancelledProbeCannotPublish() {
        SpeechPcmStream stream = new SpeechPcmStream(() -> { throw new AssertionError("unexpected audio"); });
        assertEquals(-10, stream.verifyBeforePlayback(output -> 0));
        assertEquals(-11, stream.verifyBeforePlayback(output -> {
            assertFalse(output.writePcm(new short[45 * 24000 + 1]));
            return -7;
        }));
        assertEquals(-7, stream.verifyBeforePlayback(output -> {
            assertTrue(output.writePcm(new short[]{1}));
            stream.close();
            return 0;
        }));
    }

    @Test public void slowInferenceCanPrepareFollowingSpeechWhileTheFirstPhraseIsPlaying() throws Exception {
        Buffer device = new Buffer();
        device.capacity = 1;
        SpeechPcmStream stream = new SpeechPcmStream(() -> device);
        try {
            assertEquals(0, stream.verifyBeforePlayback(output -> {
                assertTrue(output.writePcm(new short[]{10}));
                assertTrue(output.writePcm(new short[]{20}));
                assertEquals(0, device.written);
                return 0;
            }));
            assertTrue(device.full.await(2, TimeUnit.SECONDS));
            assertEquals(0, stream.verifyBeforePlayback(output -> {
                assertTrue(output.writePcm(new short[]{30}));
                return 0;
            }));
            assertEquals(3, stream.accepted());
            assertEquals(1, stream.written());
            stream.finish();
            assertFalse(stream.completed());
            assertTrue(stream.remainingMillis() > 0);
            // Make room as though the device has consumed its queued audio.
            synchronized (stream) {
                device.capacity = 10;
                stream.notifyAll();
            }
            long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2);
            while (stream.written() < 3 && System.nanoTime() < deadline) Thread.sleep(2);
            synchronized (stream) { device.head = 3; }
            while (!stream.completed() && System.nanoTime() < deadline) Thread.sleep(2);
            assertTrue(stream.completed());
            assertEquals(0, stream.remainingMillis());
            assertArrayEquals(new short[]{10, 20, 30}, java.util.Arrays.copyOf(device.played, 3));
            assertEquals(1, device.starts);
        } finally { stream.close(); }
    }

    @Test public void cancellationReleasesAProducerWaitingBehindTwoBufferedPhrases() throws Exception {
        Buffer device = new Buffer();
        device.capacity = 1;
        SpeechPcmStream stream = new SpeechPcmStream(() -> device);
        try {
            assertEquals(0, stream.verifyBeforePlayback(out -> out.writePcm(new short[]{1, 2}) ? 0 : -7));
            assertTrue(device.full.await(2, TimeUnit.SECONDS));
            assertEquals(0, stream.verifyBeforePlayback(out -> out.writePcm(new short[]{3}) ? 0 : -7));
            CountDownLatch generated = new CountDownLatch(1);
            FutureTask<Integer> third = new FutureTask<>(() -> stream.verifyBeforePlayback(out -> {
                assertTrue(out.writePcm(new short[]{4}));
                generated.countDown();
                return 0;
            }));
            new Thread(third).start();
            assertTrue(generated.await(2, TimeUnit.SECONDS));
            assertFalse(third.isDone());
            assertEquals(3, stream.accepted());
            stream.close();
            assertEquals(-7, (int) third.get(2, TimeUnit.SECONDS));
            assertEquals(1, device.written);
            assertEquals(1, device.closes);
        } finally { stream.close(); }
    }

    @Test public void newFeederReportsRejectedOutputBeforePublishingToDevice() {
        SpeechPcmStream stream = new SpeechPcmStream(() -> { throw new IllegalStateException("route unavailable"); });
        try {
            assertEquals(-7, stream.verifyBeforePlayback(out -> out.writePcm(new short[]{1}) ? 0 : -7));
            assertTrue(stream.outputFailed());
            assertFalse(stream.started());
            assertTrue(LocalAssistantSpeech.canRetryWav(-7, false, true, stream.written()));
        } finally { stream.close(); }
    }

    @Test public void lateFeederFailureCannotReplayAnAlreadyStartedAnswer() throws Exception {
        CountDownLatch rejectWrites = new CountDownLatch(1);
        Buffer device = new Buffer() {
            @Override public int write(short[] data, int start, int count) {
                return rejectWrites.getCount() == 0 ? -1 : super.write(data, start, count);
            }
        };
        device.capacity = 1;
        SpeechPcmStream stream = new SpeechPcmStream(() -> device);
        try {
            assertEquals(0, stream.verifyBeforePlayback(out -> out.writePcm(new short[]{1, 2}) ? 0 : -7));
            assertTrue(device.full.await(2, TimeUnit.SECONDS));
            rejectWrites.countDown();
            long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2);
            while (!stream.outputFailed() && System.nanoTime() < deadline) Thread.sleep(2);
            assertTrue(stream.outputFailed());
            assertEquals(1, stream.written());
            assertFalse(LocalAssistantSpeech.canRetryWav(-7, false, true, stream.written()));
            assertFalse(stream.writePcm(new short[]{3}));
        } finally { stream.close(); }
    }

    @Test public void firstBlockPlaysBeforeFinishAndContinuesOnTheSameTrack() {
        Buffer sink = new Buffer();
        SpeechPcmStream stream = new SpeechPcmStream(() -> sink);
        assertTrue(stream.writePcm(new short[80]));
        assertEquals(1, sink.starts);
        assertFalse(stream.completed());
        assertTrue(stream.writePcm(new short[110]));
        assertEquals(1, sink.starts);
        stream.finish();
        sink.head = 189;
        assertFalse(stream.completed());
        assertEquals(318, sink.written);
        sink.head = 190;
        assertTrue(stream.completed());
        stream.close();
        assertEquals(1, sink.closes);
    }

    @Test public void increasedRecoveryBufferRequiresAnUnderrunAndStaysBounded() {
        assertEquals(1920, SpeechPcmStream.recoveryFrames(0, 48000));
        assertEquals(960, SpeechPcmStream.recoveryFrames(0, 960));
        assertEquals(7200, SpeechPcmStream.recoveryFrames(1, 48000));
        assertEquals(14400, SpeechPcmStream.recoveryFrames(2, 48000));
        assertEquals(24000, SpeechPcmStream.recoveryFrames(40, 48000));
        assertEquals(6000, SpeechPcmStream.recoveryFrames(5, 6000));
    }

    @Test public void outputRouteCanDeclineBufferTuningWithoutLosingPlayableAudio() {
        assertEquals(2400, SpeechPcmStream.configuredThreshold(request -> request, 2400, 48000));
        assertEquals(48000, SpeechPcmStream.configuredThreshold(request -> {
            throw new UnsupportedOperationException("route with fixed threshold");
        }, 2400, 48000));
        assertEquals(7200, SpeechPcmStream.configuredThreshold(request -> -3, 14400, 7200));
    }

    @Test public void pauseBeforeFirstPcmWaitsForResume() throws Exception {
        Buffer sink = new Buffer();
        CountDownLatch opened = new CountDownLatch(1);
        SpeechPcmStream stream = new SpeechPcmStream(() -> { opened.countDown(); return sink; });
        stream.pause(true);
        FutureTask<Boolean> result = new FutureTask<>(() -> stream.writePcm(new short[60]));
        new Thread(result).start();
        try {
            assertTrue(opened.await(2, TimeUnit.SECONDS));
            assertEquals(0, sink.starts);
            stream.pause(false);
            assertTrue(result.get(2, TimeUnit.SECONDS));
            stream.pause(true);
            assertEquals(1, sink.pauses);
            stream.pause(false);
            assertEquals(2, sink.starts);
        } finally { stream.close(); }
    }

    @Test public void cancelUnblocksAFullBufferWithoutPlayingLateAudio() throws Exception {
        Buffer sink = new Buffer();
        sink.capacity = 8;
        SpeechPcmStream stream = new SpeechPcmStream(() -> sink);
        FutureTask<Boolean> result = new FutureTask<>(() -> stream.writePcm(new short[16]));
        new Thread(result).start();
        try {
            assertTrue(sink.full.await(2, TimeUnit.SECONDS));
            stream.close();
            assertFalse(result.get(2, TimeUnit.SECONDS));
            assertFalse(stream.writePcm(new short[1]));
            assertEquals(8, sink.written);
            assertEquals(1, sink.closes);
        } finally { stream.close(); }
    }
}
