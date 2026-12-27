package com.jimi.updatenative;

/** One bounded CPU throughput trial, using the user's normal speech on this device. */
final class SpeechCpuThreads {
    private enum Phase { BASELINE, READY, TRIAL, KEEP_BASE, KEEP_WIDE }

    private final int base;
    private final boolean enoughCores;
    private Phase phase = Phase.BASELINE;
    private int voice, sampleVoice = -1, samples, trialAnswers;
    private long compute, audio;
    private double baselineRatio;
    private boolean warmup, allowed;
    private int selected;

    SpeechCpuThreads(int availableCores) {
        base = Math.max(1, Math.min(4, availableCores - 1));
        enoughCores = availableCores >= 8;
        selected = base;
    }

    void beginAnswer(int voice, boolean allowWider) {
        this.voice = voice;
        allowed = enoughCores && allowWider;
        selected = base;
        if (!allowed) return;
        if (phase == Phase.KEEP_WIDE) { selected = 6; return; }
        if (voice != sampleVoice) return;
        if (phase == Phase.READY) phase = Phase.TRIAL;
        if (phase == Phase.TRIAL) {
            if (++trialAnswers > 3) phase = Phase.KEEP_BASE;
            else selected = 6;
        }
    }

    int threads() { return selected; }

    void modelLoaded() { warmup = true; }

    void widerFailed() {
        phase = Phase.KEEP_BASE;
        selected = base;
    }

    void sample(boolean gpu, long computeMs, long audioMs, boolean interrupted) {
        boolean first = warmup;
        warmup = false;
        if (!allowed || gpu || first || interrupted || audioMs < 2000 || computeMs <= 0) return;
        if (phase == Phase.BASELINE) {
            if (sampleVoice != voice || computeMs <= audioMs) {
                clearSamples();
                sampleVoice = voice;
            }
            if (computeMs <= audioMs) return;
        } else if (phase != Phase.TRIAL || selected != 6 || voice != sampleVoice) {
            return;
        }
        compute += computeMs;
        audio += audioMs;
        if (++samples < 2) return;
        double ratio = (double) compute / audio;
        if (phase == Phase.BASELINE) {
            baselineRatio = ratio;
            phase = Phase.READY;
        } else {
            // Avoid spending power for a difference small enough to be scheduling noise.
            phase = ratio <= baselineRatio * 0.9 ? Phase.KEEP_WIDE : Phase.KEEP_BASE;
        }
        clearSamples(); // Apply the choice only when the next answer starts.
    }

    private void clearSamples() {
        samples = 0;
        compute = audio = 0;
    }
}
