package dev.wired.database

import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import java.io.File

/** Constant database name and schema. Only bound values can originate in Dart. */
internal class RecordStore(context: Context) : SQLiteOpenHelper(
    context, File(context.noBackupFilesDir, "wired_records.db").absolutePath, null, 1,
) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE records (
                account TEXT NOT NULL, bucket TEXT NOT NULL, record_id TEXT NOT NULL,
                sort_order INTEGER NOT NULL, revision INTEGER NOT NULL CHECK(revision >= 0),
                payload TEXT NOT NULL,
                PRIMARY KEY (account, bucket, record_id)
            )""",
        )
        db.execSQL("CREATE INDEX records_page ON records(account,bucket,sort_order DESC,record_id DESC)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        error("Unsupported schema migration")
    }

    private fun key(value: Any?): String {
        require(value is String && value.isNotBlank() && value.length <= 256 && '\u0000' !in value)
        return value
    }

    private fun integer(value: Any?): Long {
        require(value is Int || value is Long)
        return (value as Number).toLong()
    }

    fun execute(operation: String, args: Map<*, *>): Any? {
        val account = key(args["account"])
        if (operation == "clearAccount") {
            return writableDatabase.delete("records", "account=?", arrayOf(account))
        }
        val bucket = key(args["collection"])
        val scope = arrayOf(account, bucket)
        return when (operation) {
            "upsert" -> write(scope, args["records"] as List<*>)
            "get" -> readableDatabase.rawQuery(
                "SELECT record_id,sort_order,revision,payload FROM records " +
                    "WHERE account=? AND bucket=? AND record_id=?",
                scope + key(args["id"]),
            ).use { if (it.moveToFirst()) it.record() else null }
            "page" -> page(scope, args)
            "delete" -> writableDatabase.delete(
                "records", "account=? AND bucket=? AND record_id=?", scope + key(args["id"]),
            )
            "clear" -> writableDatabase.delete("records", "account=? AND bucket=?", scope)
            else -> throw IllegalArgumentException("Unknown record operation")
        }
    }

    private fun write(scope: Array<String>, rows: List<*>): Int {
        require(rows.size in 1..100)
        val db = writableDatabase
        var changed = 0
        var bytes = 0
        db.beginTransaction()
        try {
            // API 26 predates UPSERT. A single bound statement compares and
            // replaces atomically. Replayed writes and lower revisions are no-ops.
            db.compileStatement(
                """INSERT OR REPLACE INTO records(account,bucket,record_id,sort_order,revision,payload)
                   SELECT ?1,?2,?3,?4,?5,?6
                   WHERE NOT EXISTS (
                       SELECT 1 FROM records WHERE account=?1 AND bucket=?2 AND record_id=?3
                       AND (revision>?5 OR (revision=?5 AND sort_order=?4 AND payload=?6))
                   )""",
            ).use { statement ->
                statement.bindString(1, scope[0])
                statement.bindString(2, scope[1])
                for (item in rows) {
                    val row = item as Map<*, *>
                    val payload = row["data"] as String
                    val size = payload.toByteArray().size
                    bytes += size
                    require(size <= MAX_ROW && bytes <= MAX_RESPONSE)
                    statement.bindString(3, key(row["id"]))
                    statement.bindLong(4, integer(row["order"]))
                    statement.bindLong(5, integer(row["revision"]).also { require(it >= 0) })
                    statement.bindString(6, payload)
                    changed += statement.executeUpdateDelete()
                }
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return changed
    }

    private fun Cursor.record() = mapOf(
        "id" to getString(0), "order" to getLong(1),
        "revision" to getLong(2), "data" to getString(3),
    )

    private fun page(scope: Array<String>, args: Map<*, *>): Map<String, Any> {
        val limit = integer(args["limit"]).also { require(it in 1..100) }.toInt()
        val values = scope.toMutableList()
        val after = args["after"] as? Map<*, *>
        var sql = "SELECT record_id,sort_order,revision,payload FROM records WHERE account=? AND bucket=?"
        if (after != null) {
            val rank = integer(after["order"]).toString()
            sql += " AND sort_order<=? AND (sort_order<? OR record_id<?)"
            values.addAll(listOf(rank, rank, key(after["id"])))
        }
        sql += " ORDER BY sort_order DESC,record_id DESC LIMIT ?"
        values.add((limit + 1).toString())
        val result = mutableListOf<Map<String, Any>>()
        var bytes = 0
        var more = false
        readableDatabase.rawQuery(sql, values.toTypedArray()).use { cursor ->
            while (cursor.moveToNext()) {
                bytes += cursor.getString(3).toByteArray().size
                if (result.size == limit || bytes > MAX_RESPONSE) {
                    more = true
                    break
                }
                result.add(cursor.record())
            }
        }
        return mapOf("records" to result, "more" to more)
    }

    private companion object {
        const val MAX_ROW = 128 * 1024
        const val MAX_RESPONSE = 512 * 1024
    }
}
