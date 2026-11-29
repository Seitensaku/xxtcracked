# Keep Chaquopy Python bridge classes, AndroidHostDelegate, and @JavascriptInterface methods
-keep class com.chaquo.python.** { *; }
-keep class com.studystudio.neo.runtime.AndroidHostDelegate { *; }
-keepclassmembers class com.studystudio.neo.webview.GpsBridge {
    @android.webkit.JavascriptInterface <methods>;
}
