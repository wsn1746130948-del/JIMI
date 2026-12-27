# engine_network 0.1.0 · 受限来源的 HTTP 通信

普通 wired 的可选纯 Dart 配套模块，依赖 `engine_core ^0.1.0`，运行环境需要 `dart:io`。服务通过公开类型 `NetworkClient` 获取。适合列表读取、消息提交、附件上传与下载，以及有流式返回协议的服务。注册和启动不会主动联网，不做登录、服务发现、后台轮询或数据落盘。

## 启动与身份

在宿主的 pubspec 中引入 `engine_core` 和 `engine_network`。在唯一主模块启动前调用 `register`。空许可列表会拒绝所有请求，因此独立验收程序可以保持离线。具备联网需求的 Android 宿主还需自行声明互联网访问能力。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';

void install(EngineCore core, Uri origin) {
  core.register(NetworkModule(
    allowedOrigins: [origin],
    maxResponseBytes: 32 * 1024 * 1024,
    maxUploadBytes: 33 * 1024 * 1024,
  ));
}

Future<Object?> loadPage(EngineCore core, Uri endpoint,
    String account, NetworkCancel session) {
  final client = core.service<NetworkClient>();
  return client.getJson(
    endpoint,
    headers: {'X-Account': account},
    cancel: session,
  );
}
```

来源由协议、主机和端口组成，注册时不带路径、查询或账号信息。默认只允许 HTTPS。仅当 `allowLoopbackHttp: true` 且明确登记带端口的 `127.0.0.1` 或 `[::1]` 时，允许本机 HTTP 测试。回环地址不能用任意域名替代。此白名单按来源生效，宿主仍需限制业务允许访问的路径。

账号或页面建立时创建一个 `NetworkCancel()`，同一范围的所有请求可共用。离开或换账号时调用 `cancel()`，新会话必须使用新令牌。令牌触发后拒绝新提交，移除排队任务并中止在途请求。宿主仍需检查账号代次，忽略已经交给业务层的过期结果。取消不能撤销已由服务器处理的操作。

## API

| 调用 | 返回与限制 |
| --- | --- |
| `permits(uri)` | 与发起请求共用来源检查。读取缓存前也可调用，不发请求、不排队。已停止的服务返回 false。此方法不执行账号级授权或路径审查。 |
| `networkChanged()` | 宿主确认当前网络路径已切换后调用。淘汰旧空闲连接，避免已在途的旧连接重新进入复用池。 |
| `getJson(uri)` | GET 并解码 UTF-8 JSON，返回 Object?。空响应为 null。 |
| `getBytes(uri)` | GET 并收集为 Uint8List。默认响应上限 4 MiB。 |
| `postJson(uri, body)` | 请求入队前序列化请求体，响应为 JSON，不自动重发。 |
| `getStream(uri, onChunk)` | 每次交给消费者一个字节块，并等待该回调结束。适合写入宿主管理的临时文件。 |
| `upload(uri, filename: ..., length: ..., openRead: ...)` | 单文件 multipart POST，支持 fields、fieldName、mime。获准运行后才打开输入流，校验声明长度和实际长度，返回 JSON。 |
| `postEvents(uri, body, onEvent)` | JSON POST 后按 UTF-8 SSE 读取，只将遇到空行的完整事件送至回调。NetworkEvent 提供 type、id、data。 |
| `activeCount`、`queuedCount`、`queuedBytes` | 当前网络并发、等待数和排队请求快照的计费字节数。 |
| `allowedOrigins`、`maxConcurrent`、`maxQueued`、`maxQueuedBytes` | 只读策略。关闭引擎后旧服务不可使用，重启后重新查询服务。 |

所有传输支持 `headers`、`cancel` 和单次 `timeout`。回调可返回 Future。请求头按发起时的值传递，禁止伪造 Host、连接控制、长度、内容类型等传输字段，拒绝换行和重复头。不自动跟随重定向。自定义头及带正文的请求使用独立连接，匿名 GET 可复用有界连接池。不会自动向其他来源发送收到的 Cookie。

## 预算、重试与错误

- 默认 4 个并发、32 个等待位置和 8 MiB 等待字节预算。计费包括 URI、请求头、JSON 正文和 multipart 前后缀，不包括调用者保存在闭包中的对象及磁盘文件。默认上传总量为 16 MiB，计入 multipart 边界。响应上限同样适用于流式读取和解压后的数据总量。
- 默认总时限 18 秒，排队、传输、等待消费者和重试共用预算。仅缓冲型 GET 在连接中断、超时或 HTTP 502、503、504 后可重试一次。传入 `fallback` 时，首次尝试分配剩余时限的约三分之二，并在短暂等待后使用传入的完整备用 URI。主备来源都需登记。携带自定义头时不允许跨来源回退，原始查询不会自动复制。需要按两条线路分别授予凭据时，由宿主显式发起独立请求并共享剩余时间预算。
- 流式 GET、JSON POST、SSE 和上传不会自动重试。接收 SSE 时不解释模型专属结束标志，不重放推理请求。宿主负责回调的业务取消、临时文件删除和最终文件校验。
- 捕获 `NetworkException` 并按 `failure` 分类处理。来源与参数校验对应 notAllowed、invalidRequest，队列达到上限对应 busy，取消或停机对应 cancelled、stopped，传输异常包括 timeout、unavailable、tls、status。HTTP 状态可通过 `httpStatus` 获取。超限、数据损坏和消费者异常对应 tooLarge、invalidData、consumer。异常不回显地址、账号头或响应正文。

## 换网与超时

宿主从自己的平台网络观察器确认 Wi-Fi、移动数据等活动路径实际改变后，可调用 `core.service<NetworkClient>().networkChanged()`。建议合并重复信号，避免仅凭一次网络状态提示中断正常下载。纯 Dart 服务不会自行监听手机网络，也无需轮询。若首轮缓冲型 GET 仍在等待，通知会关闭旧连接，重连沿用原请求最多一次的重试额度、指定备用线路与剩余时限。正在重试的请求和 POST、上传、SSE、流式下载继续由当前连接处理，不自动重发。需要终止时由宿主调用该请求的 `NetworkCancel.cancel()`。

构造请求快照和解析 JSON 都计入时限。同步代码执行中无法被 Dart 定时器抢占，服务在回到读取流程、派发下一条缓冲事件、接受最终结果前再次核对单调时钟。已经开始的消费者回调仍由宿主负责停止，不会撤回已发生的写入。文件选择器应返回按需订阅的流。若 `openRead` 内已取消请求，服务不会再订阅返回的流。若上传源停滞且系统未立即报告连接中断，达到总时限后会撤销输入订阅并释放并发位置。

## 与手机版 JIMI 的分工

网络策略参考手机端 `ApiClient.request` 的限时读取、幂等重试和 `upload_bytes` 的单文件表单，以及聊天媒体的禁止重定向和流式写入。宿主负责服务器选择、账号快照、认证、功能开关、响应业务错误与本地缓存。JIMI 当前 AI 通道按整份 JSON 返回，只有真正支持 SSE 的新端点才使用 `postEvents`。引擎不包含服务器地址、密钥或真实账号。

## 验收

在本目录运行 `dart pub get`、`dart analyze`、`dart test -r expanded`。测试仅临时监听本机回环端口，使用合成请求和响应。覆盖并发、排队字节与时限、重试、主备回退、取消、跨来源限制、重定向、压缩响应上限、SSE 分块、上传长度与停机重启。未连接生产服务，未验证真机链路和公网 TLS。
