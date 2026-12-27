import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_update_native/src/oxygen_suggestion.dart';
import 'package:provider/provider.dart';

class _OfflineBackend extends FletBackend {
  _OfflineBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1/oxygen-offline'),
        assetsDir: '',
        multiView: false,
        extensions: [],
      );

  int selections = 0;

  @override
  void triggerControlEvent(Control control, String name, [dynamic data]) {
    if (name == 'select') selections++;
  }
}

void main() {
  for (final reduced in [false, true]) {
    testWidgets(
      'suggestion ${reduced ? "respects reduced motion" : "moves into the real bubble"}',
      (tester) async {
        final backend = _OfflineBackend();
        final source = Control.fromMap({
          '_c': 'JimiOxygenSuggestion',
          '_i': 5,
          'token': 'selection',
          'text': '想看哪部番剧？',
          'on_select': true,
        }, backend);
        final target = Control.fromMap({
          '_c': 'JimiOxygenSuggestion',
          '_i': 6,
          'token': 'selection',
          'destination': true,
          'content': {'_c': 'Text', '_i': 7, 'value': '实际发送气泡'},
        }, backend);
        var sent = false;
        late StateSetter update;
        await tester.pumpWidget(
          ChangeNotifierProvider<FletBackend>.value(
            value: backend,
            child: MaterialApp(
              home: MediaQuery(
                data: MediaQueryData(disableAnimations: reduced),
                child: Scaffold(
                  body: StatefulBuilder(
                    builder: (_, setState) {
                      update = setState;
                      return OxygenSuggestionStage(
                        active: true,
                        child: sent
                            ? Align(
                                alignment: Alignment.bottomRight,
                                child: SizedBox(
                                  width: 150,
                                  height: 50,
                                  child: OxygenSuggestionAnchorControl(
                                    control: target,
                                  ),
                                ),
                              )
                            : Align(
                                alignment: Alignment.center,
                                child: SizedBox(
                                  width: 400,
                                  child: OxygenSuggestionAnchorControl(
                                    control: source,
                                  ),
                                ),
                              ),
                      );
                    },
                  ),
                ),
              ),
            ),
          ),
        );
        final sourceAnchor = find.byType(OxygenSuggestionAnchorControl);
        final origin = tester.getRect(sourceAnchor);
        await tester.tap(sourceAnchor);
        await tester.pump();
        final flight = find.byKey(const ValueKey('oxygen-suggestion-flight'));
        expect(backend.selections, 1);
        if (!reduced) {
          expect(tester.getRect(flight), origin);
          await tester.tapAt(origin.center);
          expect(backend.selections, 1);
        }
        update(() => sent = true);
        await tester.pump();
        final destination = tester.getRect(sourceAnchor);
        final opacity = find.descendant(
          of: sourceAnchor,
          matching: find.byType(Opacity),
        );
        if (!reduced) {
          expect(tester.widget<Opacity>(opacity).opacity, 0);
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 160));
          final travelled = tester.getRect(flight);
          expect(travelled.top, greaterThan(origin.top));
          expect(travelled.top, lessThan(destination.top));
          expect(travelled.width, lessThan(origin.width));
          expect(travelled.width, greaterThan(destination.width));
        }
        await tester.pumpAndSettle();
        expect(tester.widget<Opacity>(opacity).opacity, 1);
        expect(flight, findsNothing);
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
        backend.dispose();
      },
    );
  }
}
