# engine_database 0.1.0 · 本地结构化记录

普通 wired 的可选数据库配套模块。公开服务 `RecordDatabase` 使用账号和集合隔离记录，支持批量写入、按修订号更新、游标分页、清理和关闭后重开。当前默认实现适用于 Android 8.0（API 26）以上，依赖 Flutter 及 [engine_core](../engine_core/lib/engine_core.dart) ^0.1.0。

可用于本地目录、公开内容摘要、播放位置和离线索引。账号标识由宿主提供，建议使用稳定且不直接暴露手机号的服务端与账号组合标识。区分不同服务端和账号的同时，在一个账号下可将普通会话索引、收藏和媒体进度放入不同集合。账号校验、用户同意、保留期限及内容分类由宿主处理。

**存储边界**　插件在应用私有的 `noBackupFilesDir/wired_records.db` 使用普通 SQLite。它不提供数据库加密，不能用于明文口令、凭证、密钥或加密会话正文。敏感数据使用 [engine_vault](../engine_vault/README.md) 对应接口。没有请求共享存储或网络权限。清除记录属于逻辑删除。

## 装配与使用

Flutter 应用添加指向 `packages/engine_database` 与 `packages/engine_core` 的路径依赖并运行 `flutter pub get`。标准 Android Flutter 宿主自动注册 `dev.wired.database.WiredDatabasePlugin`。保留宿主默认插件注册，重新编译应用。使用同一主模块完成装配，启动时不会打开数据库。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_database/engine_database.dart';

void installRecords(EngineCore core) {
  core.register(DatabaseModule());
}

// 主模块启动后调用。使用独立测试账号和集合。
Future<void> checkRecords(EngineCore core) async {
  final db = core.service<RecordDatabase>();
  final shelf = db.scope('demo-local', 'reading-progress');
  await shelf.upsert(const [
    StoredRecord(id: 'chapter-01', order: 100, revision: 2, data: {'page': 6}),
    StoredRecord(id: 'chapter-02', order: 100, revision: 1, data: {'page': 3}),
  ]);
  final first = await shelf.page(limit: 1);
  if (first.next != null) {
    final second = await shelf.page(limit: 1, after: first.next);
    assert(second.records.isNotEmpty);
  }
  final current = await shelf.get('chapter-01');
  assert(current?.data['page'] == 6);
  await shelf.clear();
}
```

## 调用约定

| 接口 | 含义和限制 |
| --- | --- |
| `db.scope(account, collection)` | 绑定账号和集合。键与记录 ID 非空白，最多 256 个 UTF-16 单元，不能含 NUL、替换字符或孤立的代理码元。有效的补充平面字符可正常使用。 |
| `scope.upsert(rows)` | 一次调用对应一次事务，返回实际变更次数。原生事务内任一行失败会回滚。每次最多 100 条，单条 JSON 正文至多 128 KiB，整批正文至多 512 KiB。 |
| `StoredRecord` | `id` 为集合内唯一标识，`order` 是稳定整数排序键，`revision` 默认 0 且非负，`data` 为可序列化成 JSON 的 Map。版本较低的写入和内容、排序、版本均相同的重放不会生效。同版本不同内容以最后一次写入为准，需要抵御延迟回填时应显式提高修订号。 |
| `scope.get(id)` | 单条查询。缺失时返回 null，存储错误作为异常返回。 |
| `scope.page(limit: 30, after: cursor)` | 按 order 降序、id 降序（SQLite BINARY）读取。每页 1 至 100 条，正文最多 512 KiB。按 `page.next == null` 判断结束。游标仅能在本次账号会话、相同集合内复用。 |
| `scope.delete(id)` / `scope.clear()` | 删除单条并返回是否删除，或清空该集合并返回删除行数。不维护删除墓碑，需要阻止迟到的重新写入时请由宿主先停掉回填。 |
| `db.releaseAccount(account)` | 账号切换或退出时让旧句柄、游标和未完成的读取失效。尚在排队的读取会跳过平台调用。磁盘内容保留，已接受的写入继续按顺序完成。再次授权后创建新句柄。 |
| `await db.clearAccount(account)` | 撤销旧句柄，并在已接受写入完成后删除该账号所有集合。仅用于用户明确要求清空本地数据的情况。删除失败时，本次运行中排在删除之后的读写和新请求都会失败，其他账号不受影响。再次成功清理后请重新取句柄。跨进程重启前，宿主需记住未完成的删除并在再次访问前重试。 |
| `await core.stop()` | 有序释放数据库，不删除数据。重新启动后须重新解析服务。 |

分页采用最后一项的排序键和 ID 作为边界，不依赖行号偏移。新插入的更靠前记录和已删除的上一页末条不会造成翻页错位。各页是独立查询，没有跨页快照。若排序键被修改，重新从首页请求。对同一业务实体保持稳定排序键，可将可变状态放在数据字段和修订号中。

## 生命周期与替换

- Android 采用 SQLiteOpenHelper，在第一次实际操作时初始化版本 1 和分页索引。检测到高版本文件会拒绝降级，保留原文件。未来结构变动需提高版本、实现显式迁移和回归测试。不要直接复用 JIMI 现有的 chat_cache.sqlite3 文件。
- SQL 使用绑定参数，由后台单线程依次执行。空闲 30 秒后工作线程可退出。Dart 层最多允许 32 个待处理请求，并给账号清理留一个位置。超限抛出 StateError，宿主可减少预取，稍后再提交。
- 为保留调用时的写入快照，JSON 编码仍在调用方 isolate 完成。Android 读取时，单条或整页累计达到 65,536 个 UTF-16 单元的 JSON 用独立 isolate 一次解码，避免每行创建新任务。小型查询就地解码。返回前会再次检查账号句柄。大型资源应放入文件缓存，数据库仅记录索引。
- 单个 Flutter 引擎使用一个活动的数据库模块。其他平台可以通过 `DatabaseModule(transport: ...)` 替换 RecordTransport。适配器接收操作名和附带会话编号的参数。写入行包含 id、order、revision、data（JSON 字符串），分页返回 records 和 more。操作名、返回值和错误传播以 [公开入口](lib/engine_database.dart) 和 [通道测试](test/database_test.dart) 为准。默认 Android 插件仅执行内建操作，不接收外部 SQL。

## 验证

本目录运行以下检查。

```powershell
flutter pub get
dart analyze
flutter test --no-pub
```

先在验收宿主 example 运行 `flutter pub get`。进入 example/android 运行以下命令，Windows 中文路径可保留路径检查参数。离线时可用 `-Drobolectric.dependency.dir` 指向缓存的 API 34 android-all-instrumented JAR 所在目录。

```powershell
.\gradlew.bat "-Pandroid.overridePathCheck=true" :engine_database:compileDebugKotlin :engine_database:testDebugUnitTest
```

Dart 测试通过隔离通道检查序列化、过期读取、队列、错误恢复和重启。原生测试使用 Robolectric API 34 的 NATIVE SQLite，检查数据库文件头、SQL 事务回滚、版本、关闭重开、更新冲突和分页行为。测试只写隔离样例，不代表真机性能。真机验收时应使用独立测试账号，跨进程重启检查保留记录，再验证清除不会影响其他账号。
