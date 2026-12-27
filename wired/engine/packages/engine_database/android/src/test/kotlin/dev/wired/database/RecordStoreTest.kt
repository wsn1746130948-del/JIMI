package dev.wired.database

import android.app.Application
import java.io.File
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.SQLiteMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE)
@SQLiteMode(SQLiteMode.Mode.NATIVE)
class RecordStoreTest {
    private lateinit var app: Application
    private lateinit var store: RecordStore
    private lateinit var file: File
    private val scope = mapOf("account" to "demo", "collection" to "preview")

    @Before fun setup() {
        app = RuntimeEnvironment.getApplication()
        file = File(app.noBackupFilesDir, "wired_records.db")
        store = RecordStore(app)
    }

    @After fun tearDown() = store.close()

    private fun row(id: String, order: Long, revision: Long = 1L, value: String = "{}") =
        mapOf("id" to id, "order" to order, "revision" to revision, "data" to value)

    private fun write(vararg rows: Map<String, Any>, target: Map<String, String> = scope) =
        store.execute("upsert", target + mapOf("records" to rows.toList()))

    private fun read(id: String, target: Map<String, String> = scope) =
        store.execute("get", target + ("id" to id))

    private fun page(limit: Int, after: Map<*, *>? = null): Map<*, *> =
        store.execute("page", scope + mapOf("limit" to limit, "after" to after)) as Map<*, *>

    @Test fun fileAndSchemaPersistAcrossRealSQLiteReopen() {
        val entry = row("a", 12345678901L, value = """{"label":"收藏"}""")
        assertEquals(1, write(entry))
        val db = store.readableDatabase
        assertEquals(1, db.version)
        db.rawQuery("SELECT sqlite_version()", null).use {
            assertTrue(it.moveToFirst())
            assertTrue(it.getString(0).startsWith("3."))
        }
        store.close()
        val header = file.inputStream().use { String(it.readNBytes(16)) }
        assertEquals("SQLite format 3\u0000", header)
        store = RecordStore(app)
        assertEquals(entry, read("a"))
    }

    @Test fun batchRollsBackOnDatabaseFailureThenDatabaseRemainsUsable() {
        val db = store.writableDatabase
        db.execSQL("""CREATE TRIGGER test_failure BEFORE INSERT ON records
            WHEN NEW.record_id='x' BEGIN SELECT RAISE(ABORT, 'test'); END""")
        assertThrows(android.database.SQLException::class.java) {
            write(row("a", 1), row("x", 2))
        }
        assertNull(read("a"))
        assertEquals(1, write(row("a", 3)))
        assertEquals(row("a", 3), read("a"))
    }

    @Test fun delayedWritesAndExactReplaysDoNotReplaceNewerData() {
        val newest = row("r", 100, 9)
        assertEquals(1, write(newest))
        assertEquals(0, write(newest))
        assertEquals(0, write(row("r", 1000, 8)))
        assertEquals(newest, read("r"))
        val updated = row("r", 101, 10)
        assertEquals(1, write(updated))
        assertEquals(updated, read("r"))
    }

    @Test fun paginationHandlesTiesNewerInsertsAndDeletedBoundary() {
        write(row("d", 5), row("b", 5), row("c", 5), row("z", 4))
        val first = page(2)
        assertEquals(true, first["more"])
        val records = first["records"] as List<*>
        assertEquals(listOf(row("d", 5), row("c", 5)), records)
        write(row("e", 6))
        assertEquals(1, store.execute("delete", scope + ("id" to "c")))
        val second = page(2, records.last() as Map<*, *>)
        assertEquals(listOf(row("b", 5), row("z", 4)), second["records"])
        assertEquals(false, second["more"])
    }

    @Test fun accountAndCollectionClearsNeverCrossScopes() {
        val other = scope + ("account" to "another")
        val collection = scope + ("collection" to "saved")
        val special = "x' OR 1=1 --"
        for ((i, s) in listOf(scope, other, collection).withIndex()) {
            write(row(special, i.toLong()), target = s)
        }
        assertEquals(1, store.execute("clear", scope))
        assertNull(read(special))
        assertEquals(row(special, 2), read(special, collection))
        assertEquals(1, store.execute("clearAccount", mapOf("account" to "demo")))
        assertNull(read(special, collection))
        assertEquals(row(special, 1), read(special, other))
    }

    @Test fun responseByteCapProducesAUsableContinuation() {
        val text = "\"" + "x".repeat(120 * 1024) + "\""
        for (i in 1..6) write(row(i.toString(), i.toLong(), value = text))
        val first = page(100)
        assertEquals(true, first["more"])
        val records = first["records"] as List<*>
        assertEquals(4, records.size)
        val next = page(100, records.last() as Map<*, *>)
        assertEquals(false, next["more"])
        assertEquals(2, (next["records"] as List<*>).size)
    }

    @Test fun newerDatabaseIsRejectedWithoutErasingIt() {
        write(row("keep", 1))
        store.writableDatabase.version = 2
        store.close()
        store = RecordStore(app)
        assertThrows(android.database.SQLException::class.java) { read("keep") }
        android.database.sqlite.SQLiteDatabase.openDatabase(
            file.absolutePath, null, android.database.sqlite.SQLiteDatabase.OPEN_READONLY,
        ).use { db ->
            assertEquals(2, db.version)
            db.rawQuery("SELECT record_id FROM records", null).use {
                assertTrue(it.moveToFirst())
                assertEquals("keep", it.getString(0))
            }
        }
    }
}
