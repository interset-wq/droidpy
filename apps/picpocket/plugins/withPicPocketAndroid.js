const { withAndroidManifest, withGradleProperties } = require("expo/config-plugins");

const PROPERTIES = {
  "reactNativeArchitectures": "arm64-v8a",
  "org.gradle.jvmargs": "-Xmx1536m -XX:MaxMetaspaceSize=512m -Dfile.encoding=UTF-8",
  "org.gradle.parallel": "false",
  "org.gradle.workers.max": "2",
  "kotlin.daemon.jvmargs": "-Xmx768m -XX:MaxMetaspaceSize=384m",
  "expo.useLegacyPackaging": "true",
  "android.enableMinifyInReleaseBuilds": "false",
};

module.exports = function withPicPocketAndroid(config) {
  config = withAndroidManifest(config, (mod) => {
    const application = mod.modResults.manifest.application && mod.modResults.manifest.application[0];
    if (application) {
      application.$["android:usesCleartextTraffic"] = "true";
    }
    return mod;
  });
  return withGradleProperties(config, (mod) => {
    const keys = new Set(Object.keys(PROPERTIES));
    mod.modResults = mod.modResults.filter(
      (item) => !(item.type === "property" && keys.has(item.key)),
    );
    for (const [key, value] of Object.entries(PROPERTIES)) {
      mod.modResults.push({ type: "property", key, value });
    }
    return mod;
  });
};
