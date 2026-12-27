package com.jimi.updatenative;

import java.util.List;

/** A conservative early-stop check for an unpublished 24 kHz Mandarin phrase. */
final class SpeechTextCoverage {
    static final int TOO_SHORT = -12;
    private static final int WINDOW = 480; // 20 ms at 24 kHz

    private SpeechTextCoverage() {}

    static int minimumActiveFrames(String text) {
        int han = 0;
        for (int i = 0; i < text.length(); ) {
            int cp = text.codePointAt(i);
            if (Character.UnicodeScript.of(cp) == Character.UnicodeScript.HAN) han++;
            i += Character.charCount(cp);
        }
        // Short interjections, Latin abbreviations, numbers and punctuation are
        // poor predictors of spoken duration. Allow elision of two Han syllables
        // and as little as 40 ms of speech per remaining syllable.
        return han < 10 ? 0 : (han - 2) * 960;
    }

    static boolean covers(List<short[]> blocks, int totalFrames, int minimumFrames) {
        if (totalFrames < minimumFrames) return false;
        // A full native codec frame lasts 80 ms. Even a short interjection
        // should have one audible window, while a longer phrase needs two.
        int requiredAudible = totalFrames >= 12000 ? 2 * WINDOW : totalFrames >= 1920 ? WINDOW : 0;
        if (minimumFrames == 0 && requiredAudible == 0) return true;
        int peak = 0;
        for (short[] block : blocks)
            for (short sample : block) peak = Math.max(peak, Math.abs((int) sample));
        if (peak == 0) return false;
        // Scale down for quiet voices. A long silent tail must not count as words.
        int floor = Math.min(32, Math.max(1, peak / 32));
        int active = 0, audible = 0, count = 0;
        long energy = 0;
        for (short[] block : blocks) {
            for (short sample : block) {
                energy += (long) sample * sample;
                if (++count == WINDOW) {
                    if (energy >= (long) floor * floor * count) active += count;
                    if (energy >= 32L * 32 * count) audible += count;
                    if (active >= minimumFrames && audible >= requiredAudible) return true;
                    count = 0;
                    energy = 0;
                }
            }
        }
        if (count > 0 && energy >= (long) floor * floor * count) active += count;
        if (count > 0 && energy >= 32L * 32 * count) audible += count;
        return active >= minimumFrames && audible >= requiredAudible;
    }
}
