// 维护说明（职责与约束）
// 项目对上游协程辅助函数的适配层；保持与已固定的 Compose／Backdrop 版本匹配。
// 这里只调整协程上下文适配，不应夹带页面状态或业务请求。

package com.kyant.backdrop.catalog.utils

import kotlinx.coroutines.android.awaitFrame

// 将上游 expect 适配到 Android 协程帧等待；此调用解析到导入的 kotlinx.coroutines.android.awaitFrame。
actual suspend fun awaitFrame() {
    awaitFrame()
}
