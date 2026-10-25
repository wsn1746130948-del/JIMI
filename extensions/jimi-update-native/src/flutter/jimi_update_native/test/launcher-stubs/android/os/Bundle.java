package android.os;

import java.util.HashMap;

public final class Bundle extends HashMap<String, Object> {
    public void putString(String key, String value) { put(key, value); }
    public String getString(String key) { return (String) get(key); }
}
