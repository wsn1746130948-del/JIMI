import 'dart:async';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:sherpa_onnx/sherpa_onnx.dart' as sherpa;

/// Only the Ultra engine installs this handler. The existing JIMI activity
/// continues to use its own voice engine and native plugin registration.
void installRigVoice() {
  const channel = MethodChannel('dev.wired.ultra/offline');
  Future<String>? pending;
  channel.setMethodCallHandler((call) async {
    if (call.method != 'recognize') throw MissingPluginException();
    if (pending != null) throw PlatformException(code: 'voice_busy');
    final arguments = call.arguments;
    if (arguments is! Map) throw PlatformException(code: 'voice_invalid_input');
    final directory = arguments['directory'];
    final bytes = arguments['pcm'];
    if (directory is! String ||
        directory.isEmpty ||
        bytes is! Uint8List ||
        bytes.isEmpty ||
        bytes.length.isOdd ||
        bytes.length > 16000 * 2 * 12) {
      throw PlatformException(code: 'voice_invalid_input');
    }

    // Keep the decoder off the UI thread. Retain the busy guard until the
    // original operation actually finishes, even if the platform times out.
    final samples = TransferableTypedData.fromList([bytes]);
    bytes.fillRange(0, bytes.length, 0);
    final task = _recognize(samples, directory).whenComplete(() {
      pending = null;
    });
    pending = task;
    try {
      return await task.timeout(const Duration(seconds: 24));
    } on TimeoutException {
      throw PlatformException(code: 'voice_timeout');
    } catch (_) {
      throw PlatformException(code: 'voice_unavailable');
    }
  });
}

Future<String> _recognize(TransferableTypedData pcm, String directory) =>
    Isolate.run(() {
      final raw = pcm.materialize().asInt16List();
      final samples = Float32List(raw.length);
      for (int i = 0; i < raw.length; i++) {
        samples[i] = raw[i] / 32768.0;
      }
      raw.fillRange(0, raw.length, 0);
      sherpa.initBindings();
      final recognizer = sherpa.OnlineRecognizer(
        sherpa.OnlineRecognizerConfig(
          model: sherpa.OnlineModelConfig(
            zipformer2Ctc: sherpa.OnlineZipformer2CtcModelConfig(
              model: '$directory/model.int8.onnx',
            ),
            tokens: '$directory/tokens.txt',
            numThreads: 2,
            debug: false,
          ),
          enableEndpoint: false,
        ),
      );
      try {
        final stream = recognizer.createStream();
        try {
          stream.acceptWaveform(samples: samples, sampleRate: 16000);
          // Final context matches JIMI LocalVoiceTools.
          stream.acceptWaveform(
              samples: Float32List(4800), sampleRate: 16000);
          stream.inputFinished();
          while (recognizer.isReady(stream)) {
            recognizer.decode(stream);
          }
          return recognizer.getResult(stream).text.trim();
        } finally {
          samples.fillRange(0, samples.length, 0);
          stream.free();
        }
      } finally {
        recognizer.free();
      }
    });
