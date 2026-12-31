"""Derive target Python includes from droidpy's PYO3_CROSS_LIB_DIR layout."""

from pathlib import Path
import sys

source = Path(sys.argv[1]) / "src" / "rust" / "cryptography-cffi" / "build.rs"
text = source.read_text(encoding="utf-8")
old = '''    let python_includes = if let Ok(lib_dir) = env::var("PYO3_CROSS_LIB_DIR") {
        let lib = Path::new(&lib_dir);
        let py_ver = lib
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("python3");
        let prefix = lib
            .parent()
            .and_then(|p| p.parent())
            .expect("PYO3_CROSS_LIB_DIR has unexpected layout");
        prefix
            .join("include")
            .join(py_ver)
            .to_string_lossy()
            .into_owned()
    } else {
'''
new = '''    let python_includes = if let Ok(lib_dir) = env::var("PYO3_CROSS_LIB_DIR") {
        let lib = Path::new(&lib_dir);
        let prefix = if lib.file_name().and_then(|s| s.to_str()) == Some("lib") {
            lib.parent()
                .expect("PYO3_CROSS_LIB_DIR has unexpected layout")
        } else {
            lib.parent()
                .and_then(|p| p.parent())
                .expect("PYO3_CROSS_LIB_DIR has unexpected layout")
        };
        let py_ver = env::var("PYO3_CROSS_PYTHON_VERSION")
            .map(|version| format!("python{}", version))
            .unwrap_or_else(|_| "python3".to_string());
        prefix
            .join("include")
            .join(py_ver)
            .to_string_lossy()
            .into_owned()
    } else {
'''
if old not in text:
    raise SystemExit("cryptography-cffi build.rs patch target not found")
source.write_text(text.replace(old, new, 1), encoding="utf-8")
