package dev.wired.ultra;

/** One utterance, 16 kHz mono PCM16 LE. Keeps only statistics, never audio. */
final class RigSpeechGate {
    private static final int FRAME = 320; // 20 ms
    private static final int NO_SPEECH = 4500 / 20;
    private static final int PAUSE = 900 / 20;
    private int low = -1, samples, previous, frames, recent, quiet;
    private int group, previousGroup;
    private long sum, squares, differences, groupDifferences;
    private double floor = 45;
    private boolean finished;
    private volatile boolean speech;

    boolean heardSpeech() { return speech; }

    /** Consume only the new portion of a read. A split sample spans two calls. */
    boolean accept(byte[] pcm, int offset, int length) {
        int end = offset + length;
        while (!finished && offset < end) {
            if (low < 0) {
                low = pcm[offset++] & 255;
                if (offset == end) break;
            }
            int x = low | (pcm[offset++] << 8);
            low = -1;
            sum += x;
            squares += (long) x * x;
            if (samples != 0) {
                int delta = x - previous;
                differences += (long) delta * delta;
            }
            previous = x;
            // Changes between adjacent 0.5 ms sums reject mains hum even
            // when high-frequency background noise masks it sample to sample.
            group += x;
            if ((samples & 7) == 7) {
                int delta = group - previousGroup;
                if (samples > 7) groupDifferences += (long) delta * delta;
                previousGroup = group;
                group = 0;
            }
            if (++samples == FRAME) {
                finished = evaluate();
                samples = 0;
                sum = squares = differences = groupDifferences = 0;
            }
        }
        return finished;
    }

    private boolean evaluate() {
        frames++;
        long energy = squares - sum * sum / FRAME; // remove the DC offset
        double rms = Math.sqrt((double) energy / FRAME);
        // Suppress low rumble, single-sample pops and broadband hiss. Learn
        // the ambient level from quiet frames without a blind warm-up period.
        boolean voiced = groupDifferences > energy * .34 && differences < energy * 1.45
                && rms >= (speech ? Math.max(80, floor * 1.7) : Math.max(125, floor * 2.4));
        if (!voiced) {
            double target = Math.min(rms, floor + 150);
            floor += (target - floor) * (target > floor ? .08 : .2);
        }
        recent = ((recent << 1) | (voiced ? 1 : 0)) & 0xff;
        // Require 120 ms within 160 ms to start. Ignore isolated clicks
        // during the trailing pause instead of restarting the whole timer.
        if (!speech && Integer.bitCount(recent) >= 6) speech = true;
        // Let a syllable just beginning at the waiting limit finish qualifying.
        if (!speech) return frames >= NO_SPEECH && (recent == 0 || frames >= NO_SPEECH + 8);
        quiet = voiced && Integer.bitCount(recent & 31) >= 3 ? 0 : quiet + 1;
        return quiet >= PAUSE;
    }
}
