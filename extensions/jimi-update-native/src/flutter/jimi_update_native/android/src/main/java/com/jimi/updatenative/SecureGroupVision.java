package com.jimi.updatenative;

import android.content.res.AssetManager;
import android.graphics.ImageFormat;
import android.graphics.PixelFormat;
import androidx.camera.core.ImageProxy;
import org.opencv.android.OpenCVLoader;
import org.opencv.core.*;
import org.opencv.dnn.Dnn;
import org.opencv.dnn.Net;
import org.opencv.imgproc.Imgproc;
import org.opencv.objdetect.FaceDetectorYN;
import org.opencv.objdetect.FaceRecognizerSF;
import java.io.*;
import java.nio.ByteBuffer;
import java.util.*;
import java.util.function.Consumer;

/** Single analyzer-thread owner. Camera buffers, crops and inference output never go to disk. */
final class SecureGroupVision {
    private static final int LIGHT_GRID = 16;
    private final byte[] lightCells = new byte[LIGHT_GRID * LIGHT_GRID * 3];
    private int consecutiveBlackFrames;
    private final FaceDetectorYN detector;
    private final FaceDetectorYN nearDetector;
    private final FaceRecognizerSF recognizer;
    private final Net phones;
    private final Net liveness;
    private static final byte[] SHADOW_CURVE = shadowCurve();
    private static final float DETECTION_FLOOR = .65f;
    private boolean needsFillLight;
    enum Issue { QUALITY, NO_FACE, MULTIPLE, PHONE, LIVENESS, CAMERA }
    private Issue issue = Issue.QUALITY;
    private Rect lastBox;
    private byte[] yuvBuffer;
    private String guidance = "请正对前置摄像头";
    double yaw;
    private double sampleQuality;

    SecureGroupVision(AssetManager assets) throws IOException {
        if (!OpenCVLoader.initLocal()) throw new IOException("Vision runtime unavailable");
        MatOfByte empty = new MatOfByte();
        try {
            MatOfByte model = load(assets, "face_detection_yunet_2023mar.onnx");
            try {
                detector = FaceDetectorYN.create("onnx", model, empty, new Size(640,480), DETECTION_FLOOR);
                nearDetector = FaceDetectorYN.create("onnx", model, empty, new Size(320,240), DETECTION_FLOOR);
            }
            finally { model.release(); }
            model = load(assets, "face_recognition_sface_2021dec_int8.onnx");
            try { recognizer = FaceRecognizerSF.create("onnx", model, empty); }
            finally { model.release(); }
            model = load(assets, "object_detection_nanodet_2022nov.onnx");
            try { phones = Dnn.readNetFromONNX(model); } finally { model.release(); }
            model = load(assets, "MiniFASNetV2.onnx");
            try { liveness = Dnn.readNetFromONNX(model); } finally { model.release(); }
        } finally { empty.release(); }
    }

    private static MatOfByte load(AssetManager assets, String name) throws IOException {
        try (InputStream in = assets.open("secure_group_models/" + name)) {
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            byte[] block = new byte[32768];
            int count;
            while ((count = in.read(block)) != -1) bytes.write(block, 0, count);
            return new MatOfByte(bytes.toByteArray());
        }
    }

    String guidance() { return guidance; }
    boolean needsFillLight() { return needsFillLight; }
    double sampleQuality() { return sampleQuality; }
    Issue issue() { return issue; }
    void discardWarmupTracking() { lastBox = null; }
    private byte[] reject(Issue reason, String message) { issue = reason; guidance = message; return null; }
    private byte[] requestAnotherSample(String message) {
        return reject(Issue.QUALITY, message);
    }

    static final class FrameLight {
        final boolean nearBlack;
        final int centerP50, centerP90;
        final boolean unlitGuide;

        FrameLight(boolean nearBlack, int centerP50, int centerP90, int innerP50) {
            this.nearBlack = nearBlack;
            this.centerP50 = centerP50;
            this.centerP90 = centerP90;
            this.unlitGuide = innerP50 <= 36;
        }

        boolean inspectShadows() {
            return centerP90 <= 64 || centerP50 <= 36 || unlitGuide;
        }
    }

    // Keep framing guidance separate from admission. A dark background cannot rule out
    // a useful image in the guide, and an isolated lamp cannot establish that the face is lit.
    private FrameLight measureLight(Mat upright) {
        Mat cells = new Mat();
        try {
            Imgproc.resize(upright, cells, new Size(LIGHT_GRID, LIGHT_GRID), 0, 0, Imgproc.INTER_AREA);
            if (cells.get(0, 0, lightCells) != lightCells.length)
                throw new IllegalStateException("Incomplete camera metering sample");
            FrameLight light = summarizeLight(lightCells);
            consecutiveBlackFrames = light.nearBlack ? Math.min(3, consecutiveBlackFrames + 1) : 0;
            return light;
        } finally {
            Arrays.fill(lightCells, (byte)0);
            cells.release();
        }
    }

    static FrameLight summarizeLight(byte[] cells) {
        int[] center = new int[LIGHT_GRID * LIGHT_GRID / 4];
        int[] inner = new int[LIGHT_GRID * LIGHT_GRID / 16];
        int used = 0, innerUsed = 0;
        boolean nearBlack = true;
        for (int y = 0; y < LIGHT_GRID; y++) {
            for (int x = 0; x < LIGHT_GRID; x++) {
                int offset = 3 * (y * LIGHT_GRID + x);
                int b = cells[offset] & 255, g = cells[offset + 1] & 255, r = cells[offset + 2] & 255;
                // Refuse to call a feed black when even one area contains meaningful color.
                if (Math.max(r, Math.max(g, b)) > 6) nearBlack = false;
                if (x >= LIGHT_GRID / 4 && x < 3 * LIGHT_GRID / 4 &&
                        y >= LIGHT_GRID / 4 && y < 3 * LIGHT_GRID / 4) {
                    int luma = (77 * r + 150 * g + 29 * b + 128) >> 8;
                    center[used++] = luma;
                    if (x >= 3 * LIGHT_GRID / 8 && x < 5 * LIGHT_GRID / 8 &&
                            y >= 3 * LIGHT_GRID / 8 && y < 5 * LIGHT_GRID / 8) inner[innerUsed++] = luma;
                }
            }
        }
        Arrays.sort(center);
        Arrays.sort(inner);
        return new FrameLight(nearBlack, center[(used - 1) / 2], center[(used * 9 - 1) / 10],
                inner[(innerUsed - 1) / 2]);
    }

    // Once localized, meter the inner face in the original camera image. Background,
    // screen previews and digitally lifted pixels must not turn up the user's display.
    private boolean faceNeedsFill(Mat upright, Rect box, boolean fallback) {
        int x = Math.max(0, box.x + box.width / 4), y = Math.max(0, box.y + box.height / 4);
        int right = Math.min(upright.cols(), box.x + box.width - box.width / 4);
        int bottom = Math.min(upright.rows(), box.y + box.height - box.height / 4);
        if (right <= x || bottom <= y) return fallback;
        Mat face = upright.submat(y, bottom, x, right);
        try {
            Scalar mean = Core.mean(face);
            return 29 * mean.val[0] + 150 * mean.val[1] + 77 * mean.val[2] <= 36 * 256;
        } finally { face.release(); }
    }

    private String noFaceGuidance(FrameLight light) {
        if (light.nearBlack && consecutiveBlackFrames >= 3)
            return "前摄画面持续接近全黑，请检查镜头遮挡和系统相机开关";
        return "未找到完整人脸，请将额头和下巴放进椭圆框";
    }

    // CameraX 1.4.2 forwards the original YUV frame when its optional RGBA converter
    // fails. The detector must still inspect the whole frame, including padded camera rows.
    private boolean readBgr(ImageProxy image, Mat bgr) {
        ImageProxy.PlaneProxy[] planes = image.getPlanes();
        int width = image.getWidth(), height = image.getHeight();
        if (width <= 0 || height <= 0) return false;
        if (image.getFormat() == PixelFormat.RGBA_8888 && planes.length == 1) {
            ImageProxy.PlaneProxy plane = planes[0];
            ByteBuffer data = plane.getBuffer().slice();
            int stride = plane.getRowStride();
            if (plane.getPixelStride() != 4 || !data.isDirect() || stride < 4L * width ||
                    data.remaining() < (long)(height - 1) * stride + 4L * width) return false;
            Mat rgba = new Mat(height, width, CvType.CV_8UC4, data, stride);
            try { Imgproc.cvtColor(rgba, bgr, Imgproc.COLOR_RGBA2BGR); }
            finally { rgba.release(); }
            return true;
        }
        if (image.getFormat() != ImageFormat.YUV_420_888 || planes.length != 3 ||
                (width & 1) != 0 || (height & 1) != 0) return false;
        int ySize = Math.multiplyExact(width, height);
        int capacity = Math.addExact(ySize, ySize / 2);
        if (yuvBuffer == null || yuvBuffer.length != capacity) yuvBuffer = new byte[capacity];
        byte[] packed = yuvBuffer;
        try {
            for (int i = 0; i < 3; i++) {
                ImageProxy.PlaneProxy plane = planes[i];
                if (!copyPlane(plane.getBuffer(), plane.getRowStride(), plane.getPixelStride(),
                        i == 0 ? width : width / 2, i == 0 ? height : height / 2, packed,
                        i == 0 ? 0 : ySize + (i - 1) * (ySize / 4))) return false;
            }
            if (!isDeclaredLimitedRange(image)) prepareFullRangeForOpenCv(packed, ySize);
            Mat yuv = new Mat(height + height / 2, width, CvType.CV_8UC1);
            try {
                yuv.put(0, 0, packed);
                Imgproc.cvtColor(yuv, bgr, Imgproc.COLOR_YUV2BGR_I420);
            } finally { yuv.release(); }
            return true;
        } finally { Arrays.fill(packed, (byte)0); }
    }

    @androidx.annotation.OptIn(markerClass = androidx.camera.core.ExperimentalGetImage.class)
    private static boolean isDeclaredLimitedRange(ImageProxy frame) {
        if (android.os.Build.VERSION.SDK_INT < 33) return false;
        android.media.Image image = frame.getImage();
        if (image == null) return false;
        return android.hardware.DataSpace.getRange(image.getDataSpace()) == android.hardware.DataSpace.RANGE_LIMITED;
    }

    // CameraX 1.4.2's RGBA path uses full-swing BT.601. OpenCV's I420 path expects
    // studio levels, so sending untagged/full-range camera samples straight in crushes shadows.
    private static final byte[] VIDEO_LUMA = new byte[256], VIDEO_CHROMA = new byte[256];
    static {
        for (int sample = 0; sample < 256; sample++) {
            VIDEO_LUMA[sample] = (byte)(16 + (sample * 219 + 127) / 255);
            VIDEO_CHROMA[sample] = (byte)(128 + Math.round((sample - 128) * (224f / 255f)));
        }
    }

    static void prepareFullRangeForOpenCv(byte[] i420, int lumaBytes) {
        for (int i = 0; i < lumaBytes; i++) i420[i] = VIDEO_LUMA[i420[i] & 255];
        for (int i = lumaBytes; i < i420.length; i++) i420[i] = VIDEO_CHROMA[i420[i] & 255];
    }

    /** Copy only valid samples. U and V may be interleaved views with different starting offsets. */
    static boolean copyPlane(ByteBuffer source, int rowStride, int pixelStride, int width,
                             int height, byte[] packed, int offset) {
        if (width <= 0 || height <= 0 || pixelStride <= 0 || offset < 0 ||
                (long)width * height > packed.length - offset) return false;
        long rowBytes = (long)(width - 1) * pixelStride + 1;
        if (rowStride < rowBytes || source.remaining() < (long)(height - 1) * rowStride + rowBytes)
            return false;
        ByteBuffer data = source.slice();
        for (int row = 0; row < height; row++) {
            int start = row * rowStride;
            if (pixelStride == 1) {
                data.position(start);
                data.get(packed, offset, width);
                offset += width;
            } else {
                for (int x = 0; x < width; x++) packed[offset++] = data.get(start + x * pixelStride);
            }
        }
        return true;
    }

    /** Entry returns an identity sample. Viewing returns only an environment verdict. */
    byte[] inspect(ImageProxy image, boolean checkingEntry, Consumer<Mat> preview) {
        Mat bgr = new Mat(), upright = new Mat(), faces = new Mat();
        Mat lifted = null;
        needsFillLight = false;
        issue = Issue.QUALITY;
        try {
            if (!readBgr(image, bgr)) return reject(Issue.CAMERA, "无法读取前置摄像头画面，请退出后重试");
            switch (image.getImageInfo().getRotationDegrees()) {
                case 0: bgr.copyTo(upright); break;
                case 90: Core.rotate(bgr, upright, Core.ROTATE_90_CLOCKWISE); break;
                case 180: Core.rotate(bgr, upright, Core.ROTATE_180); break;
                case 270: Core.rotate(bgr, upright, Core.ROTATE_90_COUNTERCLOCKWISE); break;
                default: return reject(Issue.CAMERA, "无法识别摄像头画面方向，请退出后重试");
            }
            if (preview != null) preview.accept(upright);
            FrameLight light = measureLight(upright);
            needsFillLight = light.unlitGuide;
            int count = detectFaces(upright, faces);
            if (light.inspectShadows() && count >= 0 && count <= 1) {
                lifted = new Mat();
                Mat lut = new Mat(1, 256, CvType.CV_8U), extraFaces = new Mat();
                try {
                    lut.put(0, 0, SHADOW_CURVE);
                    Core.LUT(upright, lut, lifted);
                    int extraCount = detectFaces(lifted, extraFaces);
                    if (extraCount < 0 || extraCount > 1) count = extraCount;
                    else if (extraCount == 1) count = mergeFace(faces, extraFaces, 1f, 1f);
                } finally { extraFaces.release(); lut.release(); }
            }
            if (count == 0) return reject(Issue.NO_FACE, noFaceGuidance(light));
            if (count < 0) return requestAnotherSample("正在确认观看环境，请保持手机平稳");
            if (count > 1) return reject(Issue.MULTIPLE, "画面中持续出现多张人脸");
            PhoneEvidence phone = phoneEvidence(upright);
            if (lifted != null && phone == PhoneEvidence.CLEAR) phone = phoneEvidence(lifted);
            if (phone == PhoneEvidence.PHONE) return reject(Issue.PHONE, "画面中持续出现其他手机");
            if (phone == PhoneEvidence.UNKNOWN) return requestAnotherSample("正在确认观看环境，请稍候");
            // After admission only count faces and look for another phone.
            if (!checkingEntry) return new byte[0];
            float[] face = new float[15];
            faces.get(0, 0, face);
            Rect box = new Rect((int)face[0], (int)face[1], (int)face[2], (int)face[3]);
            if (lastBox != null && !continuous(lastBox, box))
                return requestAnotherSample("请保持手机平稳，重新对准镜头");
            if (box.width < 56 || box.height < 56)
                return requestAnotherSample("请稍微靠近，让整张脸留在椭圆框内");
            if (preview != null) needsFillLight = faceNeedsFill(upright, box, light.unlitGuide);
            yaw = alignedYaw(face, upright.cols(), upright.rows());
            if (!Double.isFinite(yaw))
                return requestAnotherSample("请让双眼、鼻尖和嘴角都留在取景框内");
            if (!isFrontal(yaw))
                return requestAnotherSample("请自然正对镜头");
            LiveFrame live = checkLiveness(upright, box);
            if (live == LiveFrame.RECAPTURE)
                return requestAnotherSample("正在确认活体，请保持手机平稳");
            if (live != LiveFrame.ACCEPT) return reject(Issue.LIVENESS,"连续采样仍未能确认活体，请正对镜头重试");
            lastBox = box;
            Mat aligned = new Mat(), feature = new Mat();
            try {
                recognizer.alignCrop(upright, faces, aligned);
                recognizer.feature(aligned, feature);
                if (feature.total() != 128) return requestAnotherSample("暂时未能采集面部特征，请正对镜头");
                sampleQuality = faceDetail(aligned);
                float[] embedding = new float[128];
                feature.get(0, 0, embedding);
                ByteBuffer encoded = ByteBuffer.allocate(512);
                for (float f : embedding) encoded.putFloat(f);
                Arrays.fill(embedding, 0);
                return encoded.array();
            } finally { aligned.release(); feature.release(); }
        } finally {
            if (lifted != null) lifted.release();
            bgr.release(); upright.release(); faces.release();
        }
    }


    // SFace aligns the raw image using both eyes, the nose and both mouth corners.
    // Measure relative to the line between the eyes so a tilted phone can still record a frontal face.
    static double alignedYaw(float[] f, int width, int height) {
        for (float value : f) if (!Float.isFinite(value)) return Double.NaN;
        if (f[14] < DETECTION_FLOOR || f[14] > 1) return Double.NaN;
        for (int i = 4; i < 14; i += 2) {
            float x = f[i], y = f[i + 1];
            if (x < 0 || x >= width || y < 0 || y >= height ||
                    x < f[0] || x > f[0] + f[2] || y < f[1] || y > f[1] + f[3]) return Double.NaN;
        }
        double dx = f[6] - f[4], dy = f[7] - f[5];
        double squared = dx * dx + dy * dy;
        if (dx <= 0 || squared < 12 * 12) return Double.NaN;
        double eyesX = (f[4] + f[6]) * .5, eyesY = (f[5] + f[7]) * .5;
        double noseX = f[8] - eyesX, noseY = f[9] - eyesY;
        double mouthX = (f[10] + f[12]) * .5 - eyesX, mouthY = (f[11] + f[13]) * .5 - eyesY;
        double mouthWidth = ((f[12] - f[10]) * dx + (f[13] - f[11]) * dy) / squared;
        double mouthDepth = (mouthY * dx - mouthX * dy) / squared;
        double noseDepth = (noseY * dx - noseX * dy) / squared;
        if (mouthWidth < .25 || mouthDepth < .35 || noseDepth < -.30 || noseDepth > mouthDepth + .30)
            return Double.NaN;
        return (noseX * dx + noseY * dy) / squared;
    }

    static boolean isFrontal(double yaw) { return Math.abs(yaw) <= .24; }

    // SFace normalizes scale/rotation. Rank admitted faces by detail around eyes, nose
    // and mouth; exclude the warped borders and background. This is only a tie-breaker
    // for enrollment and imposes no new sharpness threshold on dark or low-resolution cameras.
    private static double faceDetail(Mat aligned) {
        int x = aligned.cols() / 4, y = aligned.rows() / 4;
        Mat inner = aligned.submat(y, aligned.rows() - y, x, aligned.cols() - x);
        Mat gray = new Mat(), edges = new Mat();
        try {
            Imgproc.cvtColor(inner, gray, Imgproc.COLOR_BGR2GRAY);
            Imgproc.Laplacian(gray, edges, CvType.CV_16S);
            return Core.norm(edges, Core.NORM_L1) / edges.total();
        } finally { edges.release(); gray.release(); inner.release(); }
    }

    // OpenCV's gamma LUT lifts recorded shadow detail. Only location and object detection
    // see the extra rendering. Liveness, enrollment and identity always use the camera pixels.
    private static byte[] shadowCurve() {
        byte[] lut = new byte[256];
        for (int i = 0; i < lut.length; i++)
            lut[i] = (byte)Math.round(255 * Math.pow(i / 255.0, .55));
        return lut;
    }

    // The native-size pass can miss a near face while a reduced image loses a small
    // bystander. Inspect the entire image at both scales before accepting any single face.
    private int detectFaces(Mat upright, Mat faces) {
        detector.setInputSize(upright.size());
        detector.detect(upright, faces);
        if (faces.rows() > 1) return faces.rows();
        Mat small = new Mat(), closeFaces = new Mat();
        try {
            Size size = new Size((upright.cols() + 1) / 2, (upright.rows() + 1) / 2);
            Imgproc.resize(upright, small, size, 0, 0, Imgproc.INTER_AREA);
            nearDetector.setInputSize(size);
            nearDetector.detect(small, closeFaces);
            if (closeFaces.rows() == 0) return faces.rows();
            if (closeFaces.rows() > 1) return closeFaces.rows();
            return mergeFace(faces, closeFaces, (float)upright.cols() / small.cols(),
                    (float)upright.rows() / small.rows());
        } finally { small.release(); closeFaces.release(); }
    }

    // Every pass covers the same full field of view. Never pick a winner between two people.
    private static int mergeFace(Mat faces, Mat extra, float sx, float sy) {
        float[] candidate = new float[15];
        extra.get(0, 0, candidate);
        for (int i = 0; i < 14; i += 2) {
            candidate[i] *= sx;
            candidate[i + 1] *= sy;
        }
        if (!faces.empty()) {
            float[] first = new float[15];
            faces.get(0, 0, first);
            int subjects = reconcileDetections(first, candidate);
            if (subjects != 1) return subjects;
            if (first[14] >= candidate[14]) return 1;
        }
        faces.create(1, 15, CvType.CV_32F);
        faces.put(0, 0, candidate);
        return 1;
    }

    // Called only when each full-frame pass independently reports exactly one face.
    // Preserve definite simultaneous detections. Landmark jitter from two renditions
    // of one box is not evidence of two people standing in front of the camera.
    static int reconcileDetections(float[] a, float[] b) {
        for (int i = 0; i < 14; i++) if (!Float.isFinite(a[i]) || !Float.isFinite(b[i])) return -1;
        if (a[2] <= 0 || a[3] <= 0 || b[2] <= 0 || b[3] <= 0) return -1;
        double w = Math.min(a[0]+a[2], b[0]+b[2]) - Math.max(a[0], b[0]);
        double h = Math.min(a[1]+a[3], b[1]+b[3]) - Math.max(a[1], b[1]);
        if (w <= 0 || h <= 0) return 2;
        double intersection = w*h;
        double union = a[2]*a[3] + b[2]*b[3] - intersection;
        if (intersection < .05 * union) return 2;
        if (intersection < .5 * union) return -1;
        double shortSide = Math.min(Math.min(a[2], a[3]), Math.min(b[2], b[3]));
        double tolerance = .18 * shortSide;
        int agreeing = 0;
        for (int i = 4; i < 14; i += 2) {
            if (Math.hypot(a[i]-b[i], a[i+1]-b[i+1]) <= tolerance) agreeing++;
        }
        if (agreeing == 5) return 1;
        double centerDelta = Math.hypot((a[0] + a[2]/2) - (b[0] + b[2]/2),
                (a[1] + a[3]/2) - (b[1] + b[3]/2));
        return intersection >= .70 * union && centerDelta <= .16 * shortSide && agreeing >= 3 ? 1 : -1;
    }

    static boolean matches(byte[] a, byte[] b) {
        if (a == null || b == null || a.length != 512 || b.length != 512) return false;
        ByteBuffer x = ByteBuffer.wrap(a), y = ByteBuffer.wrap(b);
        double dot = 0, xx = 0, yy = 0;
        while (x.hasRemaining()) {
            double left = x.getFloat(), right = y.getFloat();
            dot += left * right; xx += left * left; yy += right * right;
        }
        double cosine = dot / Math.sqrt(xx * yy);
        // Entry also requires passive liveness and matching samples from separate frames.
        return cosine >= .45 && Double.isFinite(cosine);
    }

    private static boolean continuous(Rect a, Rect b) {
        int w = Math.min(a.x+a.width, b.x+b.width) - Math.max(a.x, b.x);
        int h = Math.min(a.y+a.height, b.y+b.height) - Math.max(a.y, b.y);
        return w > 0 && h > 0 && w * h >= .35 * Math.max(a.area(), b.area());
    }

    enum LiveFrame { ACCEPT, RECAPTURE, REJECT }

    static LiveFrame classifyLiveness(float[] logits) {
        if (logits.length != 3) return LiveFrame.REJECT;
        for (float value : logits) if (!Float.isFinite(value)) return LiveFrame.REJECT;
        double live = 1 / (1 + Math.exp((double)logits[0]-logits[1]) + Math.exp((double)logits[2]-logits[1]));
        if (live >= .80) return LiveFrame.ACCEPT;
        // Borderline evidence asks for a new frame. Only ACCEPT advances entry.
        return live > .20 ? LiveFrame.RECAPTURE : LiveFrame.REJECT;
    }

    private LiveFrame checkLiveness(Mat image, Rect face) {
        // Keep the bundled ONNX export's reference preprocessing: clipped 2.7x crop,
        // 80x80 BGR and unnormalized float intensities.
        double scale = Math.min(2.7, Math.min((image.cols()-1.0)/face.width, (image.rows()-1.0)/face.height));
        double cx = face.x + face.width/2.0, cy = face.y + face.height/2.0;
        int left = Math.max(0, (int)(cx-face.width*scale/2));
        int top = Math.max(0, (int)(cy-face.height*scale/2));
        int right = Math.min(image.cols(), 1+(int)(cx+face.width*scale/2));
        int bottom = Math.min(image.rows(), 1+(int)(cy+face.height*scale/2));
        if (right <= left || bottom <= top) return LiveFrame.REJECT;
        Mat crop = image.submat(top, bottom, left, right);
        try {
            Mat input = Dnn.blobFromImage(crop, 1, new Size(80,80), Scalar.all(0), false, false);
            try {
                liveness.setInput(input);
                Mat scores = liveness.forward();
                try {
                    if (scores.total() != 3) return LiveFrame.REJECT;
                    float[] logits = new float[3];
                    scores.get(0,0,logits);
                    return classifyLiveness(logits);
                } finally { scores.release(); }
            } finally { input.release(); }
        } finally { crop.release(); }
    }

    enum PhoneEvidence { CLEAR, PHONE, UNKNOWN }

    private static final int PHONE_CLASS = 67, PHONE_INPUT = 416;
    private static final float MIN_PHONE_SCORE = .35f;
    private static final float REVIEW_PHONE_SCORE = .30f;

    static final class PhoneProposal {
        float score;
        Rect2d bounds; // Normalized to the camera pixels, excluding letterbox padding.
    }

    // The shipped NanoDet-Plus model has a classification tensor and a box-distribution
    // tensor at each stride. A high value in the phone column alone is not a detection.
    private PhoneEvidence phoneEvidence(Mat image) {
        if (image.empty()) return PhoneEvidence.UNKNOWN;
        PhoneProposal review = new PhoneProposal();
        PhoneEvidence first = scanPhoneView(image, review, null);
        if (first != PhoneEvidence.CLEAR || review.bounds == null) return first;
        Rect2d b = review.bounds;
        int w = image.cols(), h = image.rows();
        int cw = Math.min(w, Math.max(48, (int)Math.round(1.5*b.width*w)));
        int ch = Math.min(h, Math.max(48, (int)Math.round(1.5*b.height*h)));
        if (cw == w && ch == h) return first;
        int x = Math.max(0, Math.min(w-cw, (int)Math.round((b.x + b.width/2)*w - cw/2.0)));
        int y = Math.max(0, Math.min(h-ch, (int)Math.round((b.y + b.height/2)*h - ch/2.0)));
        Rect2d expected = new Rect2d((b.x*w-x)/cw, (b.y*h-y)/ch, b.width*w/cw, b.height*h/ch);
        Mat crop = image.submat(new Rect(x, y, cw, ch));
        try { return scanPhoneView(crop, null, expected); }
        finally { crop.release(); }
    }

    private PhoneEvidence scanPhoneView(Mat image, PhoneProposal review, Rect2d expected) {
        Mat resized = new Mat(), square = new Mat(), rgb = new Mat();
        ArrayList<Mat> outputs = new ArrayList<>();
        try {
            int longest = Math.max(image.cols(), image.rows());
            int width = Math.max(1, (int)((long)PHONE_INPUT * image.cols() / longest));
            int height = Math.max(1, (int)((long)PHONE_INPUT * image.rows() / longest));
            Imgproc.resize(image, resized, new Size(width,height), 0, 0, Imgproc.INTER_AREA);
            int dx = PHONE_INPUT - width, dy = PHONE_INPUT - height;
            Core.copyMakeBorder(resized, square, dy/2, dy-dy/2, dx/2, dx-dx/2, Core.BORDER_CONSTANT, Scalar.all(0));
            Imgproc.cvtColor(square, rgb, Imgproc.COLOR_BGR2RGB);
            rgb.convertTo(rgb, CvType.CV_32F);
            Core.subtract(rgb, new Scalar(103.53,116.28,123.675), rgb);
            Core.divide(rgb, new Scalar(57.375,57.12,58.395), rgb);
            Mat blob = Dnn.blobFromImage(rgb);
            try { phones.setInput(blob); phones.forward(outputs, phones.getUnconnectedOutLayersNames()); }
            finally { blob.release(); }
            return decodePhoneOutputs(outputs, new Rect(dx/2, dy/2, width, height), review, expected);
        } catch (CvException unreadable) {
            return PhoneEvidence.UNKNOWN;
        } finally {
            for (Mat out : outputs) out.release();
            resized.release(); square.release(); rgb.release();
        }
    }

    static PhoneEvidence decodePhoneOutputs(List<Mat> outputs, Rect content, PhoneProposal review, Rect2d expected) {
        if (outputs.size() != 6) return PhoneEvidence.UNKNOWN;
        float minimum = review == null ? MIN_PHONE_SCORE : REVIEW_PHONE_SCORE;
        boolean phone = false;
        for (int level = 0; level < 3; level++) {
            int stride = 8 << level, grid = PHONE_INPUT / stride, count = grid * grid;
            Mat classes = outputs.get(2 * level), boxes = outputs.get(2 * level + 1);
            if (!isPhoneHead(classes, count, 80) || !isPhoneHead(boxes, count, 32) ||
                    !Core.checkRange(classes, true, 0, 1.000001) || !Core.checkRange(boxes))
                return PhoneEvidence.UNKNOWN;
            if (phone) continue; // Still validate all heads before permitting a positive result.
            Mat rows = classes.reshape(1, new int[]{count,80}), column = rows.col(PHONE_CLASS);
            try {
                if (Core.minMaxLoc(column).maxVal < minimum) continue;
                float[] scores = new float[count], categories = new float[80], distances = new float[32];
                if (column.get(0, 0, scores) != count * Float.BYTES) return PhoneEvidence.UNKNOWN;
                int[] index = {0, 0, 0};
                for (int i = 0; i < count; i++) {
                    if (scores[i] < minimum) continue;
                    index[1] = i;
                    if (rows.get(i, 0, categories) != categories.length * Float.BYTES ||
                            boxes.get(index, distances) != distances.length * Float.BYTES)
                        return PhoneEvidence.UNKNOWN;
                    Rect2d candidate = phoneBox(categories, distances, i, stride, content);
                    if (candidate == null) continue;
                    if (scores[i] >= MIN_PHONE_SCORE && (expected == null || samePhone(expected, candidate))) {
                        phone = true;
                        break;
                    }
                    if (review != null && scores[i] > review.score) {
                        review.score = scores[i];
                        review.bounds = candidate;
                    }
                }
            } finally { column.release(); rows.release(); }
        }
        return phone ? PhoneEvidence.PHONE : PhoneEvidence.CLEAR;
    }

    private static boolean isPhoneHead(Mat head, int count, int channels) {
        return head != null && head.type() == CvType.CV_32FC1 && head.dims() == 3 &&
                head.size(0) == 1 && head.size(1) == count && head.size(2) == channels;
    }

    static Rect2d phoneBox(float[] classes, float[] logits, int anchor, int stride, Rect content) {
        float phone = classes[PHONE_CLASS], runnerUp = 0;
        for (int i = 0; i < classes.length; i++)
            if (i != PHONE_CLASS) runnerUp = Math.max(runnerUp, classes[i]);
        // Background objects can score around .35 as both phone and another category.
        if (phone < REVIEW_PHONE_SCORE || phone - runnerUp < .10f) return null;

        int grid = PHONE_INPUT / stride;
        double x = (anchor % grid) * stride + (stride - 1) * .5;
        double y = (anchor / grid) * stride + (stride - 1) * .5;
        if (x < content.x || x >= content.x + content.width || y < content.y || y >= content.y + content.height)
            return null;
        // Four 8-bin softmax distributions predict distances in feature-grid units.
        double left = x - boxDistance(logits, 0) * stride, top = y - boxDistance(logits, 8) * stride;
        double right = x + boxDistance(logits, 16) * stride, bottom = y + boxDistance(logits, 24) * stride;
        double w = Math.min(right, content.x + content.width) - Math.max(left, content.x);
        double h = Math.min(bottom, content.y + content.height) - Math.max(top, content.y);
        // Reject tiny slivers and boxes mainly in the letterbox. Portrait, landscape and
        // diagonal phones are valid anywhere in the actual camera image.
        if (!(Math.min(w, h) >= 8 && Math.max(w, h) >= 16 && w*h >= .5*(right-left)*(bottom-top))) return null;
        return new Rect2d((Math.max(left,content.x)-content.x)/content.width,
                (Math.max(top,content.y)-content.y)/content.height, w/content.width, h/content.height);
    }

    // A second inference may upgrade borderline evidence only for the same object.
    static boolean samePhone(Rect2d a, Rect2d b) {
        double w = Math.max(0, Math.min(a.x+a.width, b.x+b.width) - Math.max(a.x,b.x));
        double h = Math.max(0, Math.min(a.y+a.height, b.y+b.height) - Math.max(a.y,b.y));
        double intersection = w*h;
        return intersection >= .5 * (a.area() + b.area() - intersection);
    }

    private static double boxDistance(float[] logits, int offset) {
        double peak = logits[offset];
        for (int i = 1; i < 8; i++) peak = Math.max(peak, logits[offset+i]);
        double total = 0, weighted = 0;
        for (int i = 0; i < 8; i++) {
            double mass = Math.exp(logits[offset+i] - peak);
            total += mass;
            weighted += i * mass;
        }
        return weighted / total;
    }
}
