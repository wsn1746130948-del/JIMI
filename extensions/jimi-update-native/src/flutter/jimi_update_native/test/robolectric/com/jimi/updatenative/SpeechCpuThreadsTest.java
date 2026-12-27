package com.jimi.updatenative;

import static org.junit.Assert.assertEquals;
import org.junit.Test;

public class SpeechCpuThreadsTest {
    private SpeechCpuThreads candidate() {
        SpeechCpuThreads cpu = new SpeechCpuThreads(8);
        cpu.beginAnswer(1, true);
        cpu.sample(false, 4500, 3000, false);
        cpu.sample(false, 6000, 4000, false);
        assertEquals(4, cpu.threads());
        return cpu;
    }

    @Test public void comparesOnlyMatchingSpeakersAndKeepsOnlyClearWins() {
        for (boolean faster : new boolean[]{true, false}) {
            SpeechCpuThreads cpu = candidate();
            cpu.beginAnswer(2, true);
            assertEquals(4, cpu.threads());
            cpu.sample(false, 300, 4000, false);
            cpu.beginAnswer(1, true);
            assertEquals(6, cpu.threads());
            cpu.modelLoaded();
            cpu.sample(false, 20000, 3000, false); // model/driver warm-up
            cpu.sample(false, 3000, 3000, true);  // scrolling or cancellation
            cpu.sample(true, 9000, 6000, false);  // different backend
            for (int i = 0; i < 2; i++) cpu.sample(false, faster ? 2600 : 4200, 3000, false);
            assertEquals(6, cpu.threads());        // no mid-answer engine swap
            cpu.beginAnswer(1, true);
            assertEquals(faster ? 6 : 4, cpu.threads());
            cpu.beginAnswer(1, false);            // thermal or battery saving
            assertEquals(4, cpu.threads());
        }
    }

    @Test public void realtimeShortAndPowerLimitedSamplesNeverStartATrial() {
        SpeechCpuThreads cpu = new SpeechCpuThreads(8);
        for (int i = 0; i < 4; i++) {
            cpu.beginAnswer(1, false);
            cpu.sample(false, 10000, 3000, false);
            cpu.beginAnswer(1, true);
            cpu.sample(false, 6000, 3000, false);
            cpu.sample(false, 1900, 3000, false);
            cpu.sample(false, 6000, 500, false);
            assertEquals(4, cpu.threads());
        }
        cpu = new SpeechCpuThreads(6);
        for (int i = 0; i < 5; i++) {
            cpu.beginAnswer(1, true);
            cpu.sample(false, 6000, 3000, false);
            assertEquals(4, cpu.threads());
        }
    }

    @Test public void failedOrInconclusiveWiderTrialExpires() {
        SpeechCpuThreads cpu = candidate();
        for (int i = 0; i < 3; i++) {
            cpu.beginAnswer(1, true);
            assertEquals(6, cpu.threads());
            cpu.sample(false, 600, 500, false);
        }
        cpu.beginAnswer(1, true);
        assertEquals(4, cpu.threads());
        cpu = candidate();
        cpu.beginAnswer(1, true);
        assertEquals(6, cpu.threads());
        cpu.widerFailed();
        assertEquals(4, cpu.threads());
        cpu.beginAnswer(1, true);
        assertEquals(4, cpu.threads());
    }
}
