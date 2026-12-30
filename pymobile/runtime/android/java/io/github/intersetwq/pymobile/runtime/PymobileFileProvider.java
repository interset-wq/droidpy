package io.github.intersetwq.pymobile.runtime;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;
import java.util.List;

/** Read-only ContentProvider for files under the app's filesDir and cacheDir. */
public final class PymobileFileProvider extends ContentProvider {
    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public String getType(Uri uri) {
        String name = uri.getLastPathSegment();
        if (name != null) {
            int dot = name.lastIndexOf('.');
            if (dot >= 0 && dot < name.length() - 1) {
                String mime = MimeTypeMap.getSingleton()
                        .getMimeTypeFromExtension(name.substring(dot + 1).toLowerCase());
                if (mime != null) {
                    return mime;
                }
            }
        }
        return "*/*";
    }

    @Override
    public Cursor query(
            Uri uri,
            String[] projection,
            String selection,
            String[] selectionArgs,
            String sortOrder) {
        File file = resolve(uri);
        String[] columns = projection != null
                ? projection
                : new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(columns);
        Object[] row = new Object[columns.length];
        for (int index = 0; index < columns.length; index++) {
            String column = columns[index];
            if (OpenableColumns.DISPLAY_NAME.equals(column)) {
                row[index] = file.getName();
            } else if (OpenableColumns.SIZE.equals(column)) {
                row[index] = file.length();
            } else {
                row[index] = null;
            }
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) {
            throw new SecurityException("PymobileFileProvider is read-only");
        }
        try {
            return ParcelFileDescriptor.open(resolve(uri), ParcelFileDescriptor.MODE_READ_ONLY);
        } catch (IllegalArgumentException error) {
            throw new FileNotFoundException(error.getMessage());
        }
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("read-only provider");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only provider");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only provider");
    }

    private File resolve(Uri uri) {
        if (getContext() == null) {
            throw new IllegalArgumentException("provider context is missing");
        }
        List<String> segments = uri.getPathSegments();
        if (segments == null || segments.size() < 2) {
            throw new IllegalArgumentException("invalid file uri");
        }
        String rootName = segments.get(0);
        File root;
        if ("f".equals(rootName)) {
            root = getContext().getFilesDir();
        } else if ("c".equals(rootName)) {
            root = getContext().getCacheDir();
        } else {
            throw new IllegalArgumentException("invalid file root");
        }
        try {
            File canonicalRoot = root.getCanonicalFile();
            File target = canonicalRoot;
            for (int index = 1; index < segments.size(); index++) {
                String part = segments.get(index);
                if (part.isEmpty() || ".".equals(part) || "..".equals(part)
                        || part.indexOf('/') >= 0 || part.indexOf('\\') >= 0
                        || part.indexOf('\0') >= 0) {
                    throw new IllegalArgumentException("invalid file path segment");
                }
                target = new File(target, part);
            }
            target = target.getCanonicalFile();
            if (!target.getPath().startsWith(canonicalRoot.getPath() + File.separator)
                    || !target.isFile()) {
                throw new IllegalArgumentException("file is not available");
            }
            return target;
        } catch (FileNotFoundException error) {
            throw new IllegalArgumentException("file is not available", error);
        } catch (java.io.IOException error) {
            throw new IllegalArgumentException("invalid file uri", error);
        }
    }
}
