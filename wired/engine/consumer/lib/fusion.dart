import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';

void main() => runApp(const MaterialApp(home: PairDemo()));

class PairDemo extends StatefulWidget {
  const PairDemo({super.key});

  @override
  State<PairDemo> createState() => _PairState();
}

class _PairState extends State<PairDemo> {
  bool split = false;

  void change(bool next) {
    setState(() => split = next);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: GlassScene(
        backdrop: const DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              colors: [Color(0xff246c92), Color(0xff251e56)],
            ),
          ),
          child: Center(
            child: Icon(Icons.waves, size: 200, color: Colors.white30),
          ),
        ),
        child: Center(
          child: SizedBox(
            width: 244,
            height: 90,
            child: GlassFusionGroup(
              expanded: split,
              onExpansionChanged: change,
              draggable: true,
              spacing: 18,
              actions: [
                GlassFusionAction(
                  id: 'join',
                  label: '合拢',
                  compactRect: const Rect.fromLTWH(65, 17, 56, 56),
                  expandedRect: const Rect.fromLTWH(16, 17, 56, 56),
                  onPressed: () => change(false),
                  child: const Icon(Icons.unfold_less),
                ),
                GlassFusionAction(
                  id: 'split',
                  label: '分开',
                  compactRect: const Rect.fromLTWH(123, 17, 56, 56),
                  expandedRect: const Rect.fromLTWH(172, 17, 56, 56),
                  onPressed: () => change(true),
                  child: const Icon(Icons.unfold_more),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
