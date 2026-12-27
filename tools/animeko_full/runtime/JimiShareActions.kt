package me.him188.ani.app.ui.main

import androidx.compose.runtime.staticCompositionLocalOf

/** Scoped to JIMI's own player Activity and the currently displayed episode. */
val LocalJimiAnimeShare = staticCompositionLocalOf<((Int, Int?, String) -> Unit)?> { null }
val LocalJimiEpisodeShare = staticCompositionLocalOf<(() -> Unit)?> { null }
