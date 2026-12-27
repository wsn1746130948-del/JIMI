package com.jimi.updatenative;

/** One observation per camera frame, regardless of how many detector passes saw the object. */
final class SecureGroupReview {
    private SecureGroupVision.Issue issue;
    private long first, last, firstClear = -1;
    private int observations;
    volatile long unsettledSince = -1;

    boolean observe(SecureGroupVision.Issue next, long now) {
        if (unsettledSince < 0) unsettledSince = now;
        firstClear = -1;
        if (next != issue || now - last > 1000) {
            issue = next;
            first = last = now;
            observations = 1;
        } else if (now - last >= 100) {
            last = now;
            observations++;
        }
        return next != SecureGroupVision.Issue.QUALITY && observations >= 3 && now - first >= 350;
    }

    boolean clearFrame(long now) {
        issue = null;
        observations = 0;
        if (unsettledSince < 0) return true;
        if (firstClear < 0 || now - firstClear > 1000) firstClear = now;
        if (now - firstClear < 150) return false;
        reset();
        return true;
    }

    void reset() {
        issue = null;
        observations = 0;
        firstClear = -1;
        unsettledSince = -1;
    }
}
