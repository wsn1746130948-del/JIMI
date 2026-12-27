package com.jimi.updatenative;

/** Compares normal playback work on the serial speech worker. No text, audio or device data is retained. */
final class SpeechBackendSpeed {
    private enum Phase { OBSERVE_GPU, TRIAL_CPU, KEEP_GPU, KEEP_CPU }

    private Phase phase = Phase.OBSERVE_GPU;
    private boolean firstAfterLoad;
    // Written by the inference worker and read when the UI requests the next text segment.
    private volatile int realtimeSamples;
    private int gpuSamples, cpuSamples, trialAnswers;
    private long gpuCompute, gpuAudio, cpuCompute, cpuAudio;

    boolean gpuForNextAnswer() {
        // Short answers may contain only the warm-up segment. Bound an
        // inconclusive trial and return to the previously working backend.
        if (phase == Phase.TRIAL_CPU && ++trialAnswers > 3) phase = Phase.KEEP_GPU;
        return phase == Phase.OBSERVE_GPU || phase == Phase.KEEP_GPU;
    }

    void modelLoaded() { firstAfterLoad = true; realtimeSamples = 0; }

    boolean needsPreparedPhrases(boolean gpu) {
        // Even a fast, previously working Vulkan engine can return many seconds
        // of near-silence on an individual phrase. Verify each before playback.
        return gpu || realtimeSamples < 2;
    }

    boolean comparingCpu() { return phase == Phase.TRIAL_CPU; }

    void cpuTrialFailed() { phase = Phase.KEEP_GPU; }

    void completed(boolean gpu, long computeMs, long audioMs, boolean motionOrCancellation) {
        // Initial shader compilation and movement can dominate the elapsed
        // time; neither should decide steady-state inference performance.
        boolean warmup = firstAfterLoad;
        firstAfterLoad = false;
        // A buffer cannot make a sustained slower-than-realtime producer keep up.
        // Require two clean measurements with scheduling headroom before exposing
        // its live PCM, and go back to complete phrases as soon as a segment slows.
        if (!warmup && !motionOrCancellation && audioMs >= 640 && computeMs > 0) {
            if (computeMs <= audioMs * .80) realtimeSamples = Math.min(2, realtimeSamples + 1);
            else if (computeMs >= audioMs * .90 || realtimeSamples < 2) realtimeSamples = 0;
        }
        if (warmup || motionOrCancellation || audioMs < 2000 || computeMs <= 0) return;
        if (gpu && phase == Phase.OBSERVE_GPU) {
            if (computeMs <= audioMs) {
                gpuSamples = 0;
                gpuCompute = 0;
                gpuAudio = 0;
                return;
            }
            gpuCompute += computeMs;
            gpuAudio += audioMs;
            if (++gpuSamples >= 2) phase = Phase.TRIAL_CPU;
        } else if (!gpu && phase == Phase.TRIAL_CPU && trialAnswers > 0) {
            cpuCompute += computeMs;
            cpuAudio += audioMs;
            if (++cpuSamples >= 2) {
                double cpuRatio = (double) cpuCompute / cpuAudio;
                double gpuRatio = (double) gpuCompute / gpuAudio;
                phase = cpuRatio < gpuRatio ? Phase.KEEP_CPU : Phase.KEEP_GPU;
            }
        }
    }
}
