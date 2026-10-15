package android.content.res;

/** JVM-only resource lookup spy. */
public final class Resources {
    public boolean missing;
    public int lookups;
    public String lastName;

    public int getIdentifier(String name, String type, String packageName) {
        if (!"style".equals(type) || !"com.test.jimi".equals(packageName)) {
            throw new AssertionError("resource lookup escaped host package");
        }
        lookups++;
        lastName = name;
        if (missing) return 0;
        if ("JimiClassicSplashTheme".equals(name)) return 101;
        if ("JimiCatSplashTheme".equals(name)) return 202;
        throw new AssertionError("unexpected persisted resource name " + name);
    }
}
