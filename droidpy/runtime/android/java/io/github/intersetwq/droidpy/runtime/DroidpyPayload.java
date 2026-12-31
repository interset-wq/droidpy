package io.github.intersetwq.droidpy.runtime;

import android.content.Context;
import android.content.res.AssetManager;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Installs the versioned runtime payload from assets into filesDir.
 *
 * Assets are copied into a temporary directory while SHA-256 is verified, then
 * renamed into place atomically. A payload id and .complete stamp make upgrades
 * and interrupted copies safe; stale payload directories are removed.
 */
public final class DroidpyPayload {
    public static final String MANIFEST_ASSET = "droidpy/manifest.json";

    public static final class Installed {
        public final String payloadId;
        public final String droidpyVersion;
        public final String payloadDir;
        public final String stdlibPath;
        public final String wheelsDir;
        public final String nativeLibraryDir;
        public final boolean reused;
        public final boolean repaired;
        public final long copyMs;
        public final long verifyMs;
        public final long totalMs;
        public final int staleRemoved;

        Installed(
                String payloadId,
                String droidpyVersion,
                String payloadDir,
                String stdlibPath,
                String wheelsDir,
                String nativeLibraryDir,
                boolean reused,
                boolean repaired,
                long copyMs,
                long verifyMs,
                long totalMs,
                int staleRemoved) {
            this.payloadId = payloadId;
            this.droidpyVersion = droidpyVersion;
            this.payloadDir = payloadDir;
            this.stdlibPath = stdlibPath;
            this.wheelsDir = wheelsDir;
            this.nativeLibraryDir = nativeLibraryDir;
            this.reused = reused;
            this.repaired = repaired;
            this.copyMs = copyMs;
            this.verifyMs = verifyMs;
            this.totalMs = totalMs;
            this.staleRemoved = staleRemoved;
        }
    }

    private static final class Wheel {
        final String name;
        final String sha256;

        Wheel(String name, String sha256) {
            this.name = name;
            this.sha256 = sha256;
        }
    }

    private static final class Manifest {
        String payloadId;
        String droidpyVersion = "unknown";
        String assetDir;
        String stdlibName;
        String stdlibSha256;
        String wheelFiles = "zip";
        final List<Wheel> wheels = new ArrayList<>();
    }

    private DroidpyPayload() {}

    public static Installed install(Context context) throws IOException {
        long startNs = System.nanoTime();
        String manifestText = readAssetText(context, MANIFEST_ASSET);
        try {
            JSONObject root = new JSONObject(manifestText);
            return installManifest(context, selectManifest(root), startNs);
        } catch (JSONException error) {
            throw new IOException("Invalid payload manifest: " + error.getMessage(), error);
        }
    }

    private static Installed installJson(Context context, JSONObject manifest, long startNs)
            throws IOException {
        return installManifest(context, selectManifest(manifest), startNs);
    }

    private static JSONObject selectManifest(JSONObject root) throws IOException {
        try {
            int format = root.optInt("format", -1);
            if (format == 1) {
                return root;
            }
            if (format != 2) {
                throw new IOException("Unsupported payload manifest format: " + format);
            }
            JSONArray payloads = root.getJSONArray("payloads");
            String[] supported = Build.SUPPORTED_ABIS;
            for (String abi : supported) {
                for (int i = 0; i < payloads.length(); i++) {
                    JSONObject item = payloads.getJSONObject(i);
                    if (abi.equals(item.optString("abi"))) {
                        return item;
                    }
                }
            }
            throw new IOException("No runtime payload matches device ABIs");
        } catch (JSONException error) {
            throw new IOException("Invalid payload manifest: " + error.getMessage(), error);
        }
    }

    private static Installed installManifest(Context context, JSONObject manifestJson, long startNs)
            throws IOException {
        Manifest manifest = parseManifest(manifestJson);
        File filesDir = context.getFilesDir();
        File baseDir = new File(filesDir, "droidpy");
        File payloadsDir = new File(baseDir, "payloads");
        File finalDir = new File(payloadsDir, manifest.payloadId);
        File tempDir = new File(payloadsDir, manifest.payloadId + ".tmp");
        String nativeDir = context.getApplicationInfo().nativeLibraryDir;

        long verifyStart = System.nanoTime();
        boolean reusable = finalDir.isDirectory() && verifyInstalled(finalDir, manifest);
        long verifyMs = (System.nanoTime() - verifyStart) / 1_000_000L;
        if (reusable) {
            int stale = cleanupStale(context, payloadsDir, finalDir.getName());
            long totalMs = (System.nanoTime() - startNs) / 1_000_000L;
            return new Installed(
                    manifest.payloadId,
                    manifest.droidpyVersion,
                    finalDir.getAbsolutePath(),
                    new File(finalDir, manifest.stdlibName).getAbsolutePath(),
                    new File(finalDir, "wheels").getAbsolutePath(),
                    nativeDir,
                    true,
                    false,
                    0,
                    verifyMs,
                    totalMs,
                    stale);
        }

        boolean repaired = finalDir.exists();
        deleteRecursive(tempDir);
        if (!tempDir.mkdirs()) {
            throw new IOException("Unable to create payload temp directory: " + tempDir);
        }
        long copyStart = System.nanoTime();
        try {
            AssetManager assets = context.getAssets();
            copyAssetWithDigest(
                    assets,
                    manifest.assetDir + "/" + manifest.stdlibName,
                    new File(tempDir, manifest.stdlibName),
                    manifest.stdlibSha256);
            File wheelsDir = new File(tempDir, "wheels");
            if (!wheelsDir.mkdirs()) {
                throw new IOException("Unable to create wheel directory: " + wheelsDir);
            }
            for (Wheel wheel : manifest.wheels) {
                copyAssetWithDigest(
                        assets,
                        manifest.assetDir + "/wheels/" + wheel.name,
                        new File(wheelsDir, wheel.name),
                        wheel.sha256);
            }
            try (OutputStream out = new FileOutputStream(new File(tempDir, ".wheel_files"))) {
                out.write((manifest.wheelFiles + "\n").getBytes(StandardCharsets.UTF_8));
            }
            String stamp = "{\"format\":1,\"payload_id\":\"" + manifest.payloadId + "\"}\n";
            try (OutputStream out = new FileOutputStream(new File(tempDir, ".complete"))) {
                out.write(stamp.getBytes(StandardCharsets.UTF_8));
            }
        } catch (IOException error) {
            deleteRecursive(tempDir);
            throw error;
        }
        long copyMs = (System.nanoTime() - copyStart) / 1_000_000L;

        if (finalDir.exists() && !deleteRecursive(finalDir)) {
            deleteRecursive(tempDir);
            throw new IOException("Unable to replace payload directory: " + finalDir);
        }
        if (!tempDir.renameTo(finalDir)) {
            deleteRecursive(tempDir);
            throw new IOException("Unable to atomically commit payload: " + finalDir);
        }
        int stale = cleanupStale(context, payloadsDir, finalDir.getName());
        long totalMs = (System.nanoTime() - startNs) / 1_000_000L;
        return new Installed(
                manifest.payloadId,
                manifest.droidpyVersion,
                finalDir.getAbsolutePath(),
                new File(finalDir, manifest.stdlibName).getAbsolutePath(),
                new File(finalDir, "wheels").getAbsolutePath(),
                nativeDir,
                false,
                repaired,
                copyMs,
                verifyMs,
                totalMs,
                stale);
    }

    private static Manifest parseManifest(JSONObject json) throws IOException {
        try {
            Manifest manifest = new Manifest();
            manifest.payloadId = requireSafeName(json.getString("payload_id"));
            manifest.droidpyVersion = requireSafeName(
                    json.optString("droidpy_version", "unknown"));
            manifest.assetDir = json.getString("asset_dir");
            if (manifest.assetDir.isEmpty() || manifest.assetDir.contains("..")) {
                throw new IOException("Invalid asset_dir in payload manifest");
            }
            JSONObject stdlib = json.getJSONObject("stdlib");
            manifest.stdlibName = requireSafeName(stdlib.getString("name"));
            manifest.stdlibSha256 = requireSha256(stdlib.getString("sha256"));
            String wheelFiles = json.optString("wheel_files", "zip");
            if (!"zip".equals(wheelFiles) && !"extract".equals(wheelFiles)) {
                throw new IOException("Unsupported wheel_files mode: " + wheelFiles);
            }
            manifest.wheelFiles = wheelFiles;
            JSONArray wheels = json.optJSONArray("wheels");
            if (wheels != null) {
                for (int i = 0; i < wheels.length(); i++) {
                    JSONObject wheel = wheels.getJSONObject(i);
                    manifest.wheels.add(new Wheel(
                            requireSafeName(wheel.getString("name")),
                            requireSha256(wheel.getString("sha256"))));
                }
            }
            return manifest;
        } catch (JSONException error) {
            throw new IOException("Invalid payload manifest: " + error.getMessage(), error);
        }
    }

    private static String requireSafeName(String value) throws IOException {
        if (value.isEmpty() || value.contains("/") || value.contains("\\") || value.contains("..")) {
            throw new IOException("Unsafe payload name: " + value);
        }
        return value;
    }

    private static String requireSha256(String value) throws IOException {
        String lower = value.toLowerCase(Locale.ROOT);
        if (lower.length() != 64) {
            throw new IOException("Invalid SHA-256 in payload manifest");
        }
        return lower;
    }

    private static boolean verifyInstalled(File dir, Manifest manifest) {
        File stamp = new File(dir, ".complete");
        if (!stamp.isFile()) {
            return false;
        }
        try {
            String text = readFileText(stamp);
            if (!text.contains("\"payload_id\":\"" + manifest.payloadId + "\"")) {
                return false;
            }
            File stdlib = new File(dir, manifest.stdlibName);
            if (!stdlib.isFile() || !manifest.stdlibSha256.equals(sha256File(stdlib))) {
                return false;
            }
            File wheelMode = new File(dir, ".wheel_files");
            if (!wheelMode.isFile() || !manifest.wheelFiles.equals(readFileText(wheelMode).trim())) {
                return false;
            }
            File wheelsDir = new File(dir, "wheels");
            for (Wheel wheel : manifest.wheels) {
                File file = new File(wheelsDir, wheel.name);
                if (!file.isFile() || !wheel.sha256.equals(sha256File(file))) {
                    return false;
                }
            }
            return true;
        } catch (IOException error) {
            return false;
        }
    }

    private static int cleanupStale(Context context, File payloadsDir, String currentId) {
        int removed = 0;
        File[] entries = payloadsDir.listFiles();
        if (entries != null) {
            for (File entry : entries) {
                if (!entry.getName().equals(currentId) && deleteRecursive(entry)) {
                    removed++;
                }
            }
        }
        File legacy = new File(context.getFilesDir(), "python");
        if (legacy.exists() && deleteRecursive(legacy)) {
            removed++;
        }
        return removed;
    }

    private static String readAssetText(Context context, String path) throws IOException {
        try (InputStream input = context.getAssets().open(path)) {
            byte[] data = readAll(input);
            return new String(data, StandardCharsets.UTF_8);
        } catch (IOException error) {
            throw new IOException("Missing payload asset: " + path, error);
        }
    }

    private static String readFileText(File file) throws IOException {
        try (InputStream input = new java.io.FileInputStream(file)) {
            return new String(readAll(input), StandardCharsets.UTF_8);
        }
    }

    private static byte[] readAll(InputStream input) throws IOException {
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        byte[] buffer = new byte[16384];
        int read;
        while ((read = input.read(buffer)) > 0) {
            out.write(buffer, 0, read);
        }
        return out.toByteArray();
    }

    private static void copyAssetWithDigest(
            AssetManager assets, String assetPath, File target, String expectedSha256)
            throws IOException {
        InputStream rawInput;
        try {
            rawInput = assets.open(assetPath);
        } catch (IOException error) {
            throw new IOException("Missing payload asset: " + assetPath, error);
        }
        MessageDigest digest = newSha256();
        try (InputStream input = rawInput; OutputStream output = new FileOutputStream(target)) {
            byte[] buffer = new byte[65536];
            int read;
            while ((read = input.read(buffer)) > 0) {
                output.write(buffer, 0, read);
                digest.update(buffer, 0, read);
            }
        }
        String actual = toHex(digest.digest());
        if (!actual.equals(expectedSha256)) {
            target.delete();
            throw new IOException(
                    "SHA-256 mismatch for " + assetPath + ": expected " + expectedSha256 + ", got " + actual);
        }
    }

    private static String sha256File(File file) throws IOException {
        MessageDigest digest = newSha256();
        try (InputStream input = new java.io.FileInputStream(file)) {
            byte[] buffer = new byte[65536];
            int read;
            while ((read = input.read(buffer)) > 0) {
                digest.update(buffer, 0, read);
            }
        }
        return toHex(digest.digest());
    }

    private static MessageDigest newSha256() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 unavailable", error);
        }
    }

    private static String toHex(byte[] data) {
        StringBuilder builder = new StringBuilder(data.length * 2);
        for (byte value : data) {
            builder.append(String.format(Locale.ROOT, "%02x", value & 0xff));
        }
        return builder.toString();
    }

    private static boolean deleteRecursive(File file) {
        if (!file.exists()) {
            return false;
        }
        boolean ok = true;
        File[] children = file.listFiles();
        if (children != null) {
            for (File child : children) {
                ok &= deleteRecursive(child);
            }
        }
        return file.delete() && ok;
    }

    /** Exercises missing and corrupt asset paths without touching the real payload. */
    private static JSONObject withFirstPayload(JSONObject root, String payloadId) throws JSONException {
        int format = root.optInt("format", -1);
        if (format == 2) {
            JSONArray payloads = new JSONArray();
            JSONObject first = new JSONObject(root.getJSONArray("payloads").getJSONObject(0).toString());
            first.put("payload_id", payloadId);
            payloads.put(first);
            JSONObject copy = new JSONObject();
            copy.put("format", 2);
            copy.put("payloads", payloads);
            return copy;
        }
        JSONObject copy = new JSONObject(root.toString());
        copy.put("payload_id", payloadId);
        return copy;
    }

    public static String verifyErrorHandling(Context context) {
        String missingMessage = "none";
        String corruptMessage = "none";
        try {
            JSONObject base = new JSONObject(readAssetText(context, MANIFEST_ASSET));
            JSONObject missing = withFirstPayload(base, "m6-error-missing");
            JSONObject firstMissing = missing.optInt("format", 1) == 2
                    ? missing.getJSONArray("payloads").getJSONObject(0) : missing;
            firstMissing.put("asset_dir", "droidpy/does-not-exist");
            try {
                installJson(context, missing, System.nanoTime());
            } catch (IOException error) {
                missingMessage = String.valueOf(error.getMessage());
            }
            JSONObject corrupt = withFirstPayload(base, "m6-error-corrupt");
            JSONObject firstCorrupt = corrupt.optInt("format", 1) == 2
                    ? corrupt.getJSONArray("payloads").getJSONObject(0) : corrupt;
            JSONObject stdlib = new JSONObject(firstCorrupt.getJSONObject("stdlib").toString());
            stdlib.put("sha256", "0000000000000000000000000000000000000000000000000000000000000000");
            firstCorrupt.put("stdlib", stdlib);
            try {
                installJson(context, corrupt, System.nanoTime());
            } catch (IOException error) {
                corruptMessage = String.valueOf(error.getMessage());
            }
        } catch (Exception error) {
            return "ok=false unexpected=" + error;
        }
        File payloads = new File(new File(context.getFilesDir(), "droidpy"), "payloads");
        boolean tempClean = true;
        File[] entries = payloads.listFiles();
        if (entries != null) {
            for (File entry : entries) {
                if (entry.getName().startsWith("m6-error-")) {
                    tempClean = false;
                }
            }
        }
        boolean ok = missingMessage.contains("Missing payload asset")
                && corruptMessage.contains("SHA-256 mismatch")
                && tempClean;
        return "ok=" + ok
                + " missing=" + missingMessage.replace(' ', '_')
                + " corrupt=" + corruptMessage.replace(' ', '_')
                + " temp_clean=" + tempClean;
    }
}
