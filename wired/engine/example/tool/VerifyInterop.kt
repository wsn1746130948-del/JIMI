package dev.example.engine_acceptance

/**
 * Offline JVM test, no Android device, HAL or Flutter required.
 * Run from example/ with Kotlin >= 2.2 and a JDK:
 *   kotlinc android/app/src/main/kotlin/dev/example/engine_acceptance/InteropWire.kt \
 *     tool/VerifyInterop.kt -include-runtime -d /tmp/interop-test.jar
 *   java -jar /tmp/interop-test.jar
 */
fun main() {
    val a = "0001020304050607"
    val b = "88898a8b8c8d8e8f"
    val c = "ffffffffffffffff"
    val table = PeerTable<Int>(b, 129)
    val beacon = InteropWire.advertise(a, 130)
    val signal = InteropWire.write(a, b, 128, 255, 256)
    var count = 0
    fun assertThat(ok: Boolean) {
        check(ok) { "case ${count + 1} failed" }
        count++
    }

    // Exact byte order, no padding, and correct unsigned high bits.
    assertThat(!InteropWire.valid("0112233"))
    assertThat(InteropWire.valid(b))
    assertThat(!InteropWire.valid(b.uppercase()))
    assertThat(beacon.toHexString() == a + "82")
    assertThat(signal.toHexString() == a + b + "80ff0100")

    // No unobserved sender, malformed/self/irrelevant beacon or stale device handle.
    assertThat(table.receive(signal, 0) == null)
    assertThat(table.observe(beacon + 0, 11, 0) == null)
    assertThat(table.observe(InteropWire.advertise(b, 128), 11, 0) == null)
    assertThat(table.observe(InteropWire.advertise(c, 2), 11, 0) == null)
    assertThat(table.observe(beacon, 11, 0)?.peer == a)
    assertThat(table.observe(beacon, 11, 999) == null)
    assertThat(table.observe(beacon, 12, 1000)?.capabilities == 130)
    assertThat(table.lookup(a, 128, 1001) == 12)
    assertThat(table.lookup(a, 2, 1001) == null)
    assertThat(table.lookup(a, 1, 1001) == null)
    assertThat(table.lookup(a, 129, 1001) == null)

    // Refuse malformed, misaddressed, duplicated, rapidly repeated and expired writes.
    assertThat(table.receive(signal + 0, 1300) == null)
    assertThat(table.receive(InteropWire.write(a, c, 128, 255, 256), 1300) == null)
    assertThat(table.receive(InteropWire.write(a, b, 128, 0, 256), 1300) == null)
    assertThat(table.receive(InteropWire.write(a, b, 128, 1, 0), 1300) == null)
    assertThat(table.receive(signal, 1300)?.opcode == 255)
    assertThat(table.receive(signal, 2000) == null)
    assertThat(table.receive(InteropWire.write(a, b, 128, 1, 255), 2000) == null)
    assertThat(table.receive(InteropWire.write(a, b, 128, 1, 257), 2100)?.peer == a)
    assertThat(table.receive(InteropWire.write(a, b, 128, 1, 258), 2200) == null)
    assertThat(table.receive(InteropWire.write(a, b, 128, 1, 258), 16001) == null)
    assertThat(table.lookup(a, 128, 16001) == null)
    table.clear()
    assertThat(table.lookup(a, 128, 16000) == null)

    // Strict bound on anonymous peer count in one session.
    repeat(128) { index ->
        val data = InteropWire.advertise(index.toLong().toHexString(), 1)
        assertThat(table.observe(data, index, 17001) != null)
    }
    assertThat(table.observe(beacon, 13, 18001) == null)
    println("PASS: $count checks for InteropWire + PeerTable")
}
