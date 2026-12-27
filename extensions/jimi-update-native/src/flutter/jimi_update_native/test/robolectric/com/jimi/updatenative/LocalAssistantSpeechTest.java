package com.jimi.updatenative;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.Map;
import org.junit.Test;

public class LocalAssistantSpeechTest {
    @Test public void retriesOnlyUnpublishedRecoverableComputeFailures() {
        for (int status : new int[] {-2, -5, -6, -8, -9, -10}) {
            assertTrue(LocalAssistantSpeech.canRetryEngine(status, false, false));
            assertFalse(LocalAssistantSpeech.canRetryEngine(status, false, true));
            assertFalse(LocalAssistantSpeech.canRetryEngine(status, true, false));
        }
        for (int status : new int[] {0, 1, -1, -3, -4, -7, -11}) {
            assertFalse(LocalAssistantSpeech.canRetryEngine(status, false, false));
        }
        assertTrue(LocalAssistantSpeech.generationError(-9, true).contains("采样异常"));
        assertTrue(LocalAssistantSpeech.generationError(-10, true).contains("未生成可播放"));
        assertTrue(LocalAssistantSpeech.generationError(-11, true).contains("长度上限"));
    }

    @Test public void temporaryWavRecoveryIsLimitedToSilentlyFailedOutput() {
        assertTrue(LocalAssistantSpeech.canRetryWav(-7, false, true, 0));
        assertFalse(LocalAssistantSpeech.canRetryWav(-7, true, true, 0));
        assertFalse(LocalAssistantSpeech.canRetryWav(-7, false, false, 0));
        assertFalse(LocalAssistantSpeech.canRetryWav(-7, false, true, 48));
        for (int status : new int[] {0, 1, -3, -4, -5, -6, -8, -9, -10, -11}) {
            assertFalse(LocalAssistantSpeech.canRetryWav(status, false, true, 0));
        }
    }

    @Test public void emptyStreamFinishesAndStaleCancelCannotAffectANewStream() {
        LocalAssistantSpeech speech = new LocalAssistantSpeech(null);
        String oldId = "11111111111111111111111111111111", id = "22222222222222222222222222222222";
        try {
            assertTrue((boolean) speech.openStream(oldId).get("segment_done"));
            assertTrue((boolean) speech.openStream(id).get("ok"));
            speech.stop(oldId);
            assertFalse((boolean) speech.streamControl(oldId, "pause").get("ok"));
            assertTrue((boolean) speech.streamControl(id, "finish").get("completed"));
        } finally { speech.close(); }
    }
    @Test public void countsOnlyMotionOverlappingTheCurrentSegment() {
        LocalAssistantSpeech.Job first = new LocalAssistantSpeech.Job("first");
        first.motion(true, 100);
        first.motion(true, 130);
        assertEquals(70, first.motionTimeAt(170));
        first.motion(false, 170);
        first.motion(false, 190);
        assertEquals(70, first.motionTimeAt(250));
        first.motion(true, 300);
        assertEquals(90, first.motionTimeAt(320));
        LocalAssistantSpeech.Job next = new LocalAssistantSpeech.Job("first");
        next.motion(true, 315);
        assertEquals(5, next.motionTimeAt(320));
    }

    @Test public void gesturesWithNoSpeechDoNotStartTheNativeEngine() {
        LocalAssistantSpeech speech = new LocalAssistantSpeech(null);
        try {
            speech.setMotionActive(true);
            speech.setMotionActive(false);
            Map<String, Object> wait = speech.motionWait("missing");
            assertFalse((boolean) wait.get("active"));
            assertEquals(0L, wait.get("wait_ms"));
        } finally {
            speech.close();
        }
    }

    @Test public void warmupMotionAndShortSegmentsCannotStartACpuTrial() {
        SpeechBackendSpeed speed = new SpeechBackendSpeed();
        speed.modelLoaded();
        speed.completed(true, 9000, 3000, false);
        speed.completed(true, 9000, 3000, true);
        speed.completed(true, 9000, 500, false);
        speed.completed(true, 3100, 3000, false);
        assertTrue(speed.gpuForNextAnswer());
        speed.completed(true, 2000, 3000, false);
        speed.completed(true, 3100, 3000, false);
        assertTrue(speed.gpuForNextAnswer());
    }

    @Test public void buffersWholePhrasesUntilEngineProvesFasterThanRealtime() {
        SpeechBackendSpeed speed = new SpeechBackendSpeed();
        speed.modelLoaded();
        assertTrue(speed.needsPreparedPhrases(false));
        speed.completed(false, 1400, 1000, false); // Slow initial warm-up.
        speed.completed(false, 750, 1000, false);
        speed.completed(false, 750, 1000, true); // Disturbed measurement.
        assertTrue(speed.needsPreparedPhrases(false));
        speed.completed(false, 750, 1000, false);
        assertFalse(speed.needsPreparedPhrases(false));
        assertTrue(speed.needsPreparedPhrases(true)); // GPU quality is checked independently of speed.
        speed.completed(false, 1250, 1000, false);
        assertTrue(speed.needsPreparedPhrases(false));
        speed.completed(false, 750, 1000, false);
        speed.modelLoaded();
        assertTrue(speed.needsPreparedPhrases(false));
    }

    private SpeechBackendSpeed slowGpu() {
        SpeechBackendSpeed speed = new SpeechBackendSpeed();
        speed.modelLoaded();
        speed.completed(true, 9000, 3000, false); // First sample is a warmup.
        speed.completed(true, 6000, 3000, false);
        speed.completed(true, 8000, 4000, false);
        return speed;
    }

    @Test public void selectsFasterBackendFromNormalLengthNormalizedCpuSegments() {
        for (boolean cpuWins : new boolean[] {true, false}) {
            SpeechBackendSpeed speed = slowGpu();
            assertFalse(speed.gpuForNextAnswer());
            speed.modelLoaded();
            speed.completed(false, 30000, 4000, false); // CPU warmup is excluded too.
            speed.completed(false, 4000, cpuWins ? 3000 : 2000, false);
            speed.completed(false, 8500, cpuWins ? 6000 : 3000, false);
            assertEquals(!cpuWins, speed.gpuForNextAnswer());
            assertEquals(!cpuWins, speed.gpuForNextAnswer());
        }
    }

    @Test public void inconclusiveCpuTrialExpiresAtAnAnswerBoundary() {
        SpeechBackendSpeed speed = slowGpu();
        assertFalse(speed.gpuForNextAnswer());
        speed.completed(false, 100, 500, false);
        assertFalse(speed.gpuForNextAnswer());
        assertFalse(speed.gpuForNextAnswer());
        assertTrue(speed.gpuForNextAnswer());
        assertTrue(speed.gpuForNextAnswer());
    }

    @Test public void failedCpuTrialReturnsToKnownGoodGpu() {
        SpeechBackendSpeed speed = slowGpu();
        assertFalse(speed.gpuForNextAnswer());
        speed.cpuTrialFailed();
        assertTrue(speed.gpuForNextAnswer());
    }
}
