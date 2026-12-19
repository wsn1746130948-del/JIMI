package dev.wired.ultra;

/** One utterance, 16 kHz mono PCM16 LE. Keeps only statistics, never audio. */
final class RigSpeechGate {
    private static final int FRAME = 320; // 20 ms
    private static final int NO_SPEECH = 4500 / 20;
    private static final int PAUSE = 900 / 20;
    private int low = -1, samples, previous, frames, recent, quiet;
    private int group, previousGroup;
    private final int[] bands = new int[FRAME / 8];
    private long sum, squares, differences, groupDifferences;
    private double floor = 3;
    private int signalFrames, voicedFrames, peak;
    private boolean finished;
    private volatile boolean speech;

    boolean heardSpeech() { return speech; }
    // Diagnostics for the completed recording. A single startup click or a
    // constant DC bias on an otherwise muted input is not a usable signal.
    boolean hasSignal() { return signalFrames >= 2; }
    int peak() { return peak; }
    int speechFrames() { return voicedFrames; }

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
            peak = Math.max(peak, Math.abs(x));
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
                bands[samples / 8] = group;
                int delta = group - previousGroup;
                if (samples > 7) groupDifferences += (long) delta * delta;
                previousGroup = group;
                group = 0;
            }
            if (++samples == FRAME) {
                finished = evaluate();
                java.util.Arrays.fill(bands, 0);
                samples = 0;
                sum = squares = differences = groupDifferences = 0;
            }
        }
        return finished;
    }

    // Filtered engine/fan noise can pass the energy and slope tests. Look for
    // a repeated pitch period (2.5 to 12 ms) in this frame's 0.5 ms sums.
    private boolean periodic() {
        int mean = (int) (sum / bands.length);
        boolean trough = false;
        for (int lag = 2; lag <= 24; lag++) {
            long dot = 0, norm = 0;
            for (int i = lag; i < bands.length; i++) {
                long a = bands[i] - mean, b = bands[i - lag] - mean;
                dot += a * b;
                norm += a * a + b * b;
            }
            if (dot < 0) trough = true;
            if (trough && lag >= 5 && 2 * dot > norm * (speech ? .40 : .45)) return true;
        }
        return false;
    }

    private boolean evaluate() {
        frames++;
        long energy = squares - sum * sum / FRAME; // remove the DC offset
        double rms = Math.sqrt((double) energy / FRAME);
        if (rms >= 3) signalFrames++;
        // Broadband hiss adds similar energy to both difference measures.
        // Discount it in the low-frequency test so hum plus hiss is still
        // rejected at low gain. Adapt only to non-speech, never to a quiet
        // syllable just below threshold. Follow a quieter room more quickly.
        boolean shaped = groupDifferences > energy * .34 + differences * .90
                && differences < energy * 1.45 && periodic();
        if (!shaped) {
            double target = Math.min(rms, floor + 150);
            floor += (target - floor) * (target > floor ? .08 : .55);
        }
        boolean voiced = shaped && rms >= (speech ? Math.max(3, floor * 1.15)
                : Math.max(4, floor * 1.30));
        if (voiced) voicedFrames++;
        recent = ((recent << 1) | (voiced ? 1 : 0)) & 0x3ffff;
        // 120 ms in 160 ms or interrupted syllables totalling 160 ms in
        // 240 ms or 180 ms in 360 ms. Ignore isolated clicks.
        if (!speech && (Integer.bitCount(recent & 255) >= 6
                || Integer.bitCount(recent & 0xfff) >= 8
                || Integer.bitCount(recent) >= 9)) speech = true;
        // Let a syllable just beginning at the waiting limit finish qualifying.
        if (!speech) return frames >= NO_SPEECH && ((recent & 255) == 0 || frames >= NO_SPEECH + 8);
        quiet = voiced && Integer.bitCount(recent & 31) >= 3 ? 0 : quiet + 1;
        return quiet >= PAUSE;
    }
}
