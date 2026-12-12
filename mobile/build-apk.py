"""Build the Kotlin/JNI + GPUI ARM64 preview using installed tools, without Gradle.

Output is a debug-signed preview, never a production signing key or store release.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid
import zipfile
import urllib.request

R8_SHA256 = "2d3ae300fc213fd5dd5623883a808194c9e02bf6fa72208cb331a1058a1779cf"


def main() -> None:
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk")
    parser.add_argument("--kotlin", type=Path, default=Path("C:/kotlinc"))
    parser.add_argument("--toolchain", default="stable")
    parser.add_argument("--r8", type=Path, default=root / "android/build/tools/r8-9.6.0.jar")
    parser.add_argument("--skip-native", action="store_true")
    args = parser.parse_args()
    tools = args.sdk / "build-tools/36.0.0"
    ndk = args.sdk / "ndk/28.2.13676358/toolchains/llvm/prebuilt/windows-x86_64/bin"
    android = args.sdk / "platforms/android-36/android.jar"
    kotlin_lib = args.kotlin / "lib"
    java = shutil.which("java")
    keytool = shutil.which("keytool")
    if not java or not keytool:
        raise RuntimeError("Install a JDK and put java/keytool on PATH")
    if not args.r8.is_file():
        args.r8.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.r8.with_suffix(".download")
        print("Downloading pinned Google R8 9.6.0...", flush=True)
        with urllib.request.urlopen("https://dl.google.com/dl/android/maven2/com/android/tools/r8/9.6.0/r8-9.6.0.jar", timeout=30) as response:
            with temporary.open("wb") as output:
                shutil.copyfileobj(response, output)
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != R8_SHA256:
            raise RuntimeError("Downloaded R8 checksum mismatch")
        temporary.replace(args.r8)
    if hashlib.sha256(args.r8.read_bytes()).hexdigest() != R8_SHA256:
        raise RuntimeError("Use the pinned R8 9.6.0 artifact")
    for required in [android, kotlin_lib / "kotlin-compiler.jar", tools / "aapt2.exe", args.r8, ndk / "clang.exe"]:
        if not required.is_file():
            raise FileNotFoundError(required)

    build = root / "android/build"
    stage = build / f"stage-{uuid.uuid4().hex}"
    stage.mkdir(parents=True)
    dex = stage / "dex"
    dex.mkdir()
    environment = os.environ.copy()
    log = stage / "build.log"

    def run(command: list[str | Path], cwd: Path = root, capture: bool = False) -> str:
        result = subprocess.run(
            [str(part) for part in command], cwd=cwd, env=environment,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", check=False,
        )
        with log.open("a", encoding="utf-8") as stream:
            stream.write(result.stdout)
        if not capture and result.stdout:
            lines = result.stdout.splitlines()
            print("\n".join(lines[-35:]), flush=True)
            if len(lines) > 35:
                print(f"Full output: {log}", flush=True)
        if result.returncode:
            raise RuntimeError(f"{Path(str(command[0])).name} failed ({result.returncode}); see {log}")
        return result.stdout.strip()

    # Compile the Kotlin host using the existing compiler, no download or installer.
    print("Compiling Kotlin host...", flush=True)
    classes = stage / "host.jar"
    stdlib = kotlin_lib / "kotlin-stdlib.jar"
    annotation = kotlin_lib / "annotations-13.0.jar"
    classpath = os.pathsep.join(str(path) for path in [android, stdlib, annotation])
    run([java, "-Xmx1g", "-cp", kotlin_lib / "*", "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
         "-no-stdlib", "-no-reflect", "-jvm-target", "1.8", "-classpath", classpath,
         "-d", classes, *sorted((root / "android/src").rglob("*.kt"))])
    print("Compiling Android DEX and resources...", flush=True)
    run([java, "-Xmx1g", "-cp", args.r8, "com.android.tools.r8.D8",
         "--lib", android, "--min-api", "26", "--output", dex, classes, stdlib])
    resources = stage / "resources.zip"
    run([tools / "aapt2.exe", "compile", "--dir", root / "android/res", "-o", resources])
    base = stage / "base.apk"
    run([tools / "aapt2.exe", "link", "-I", android, "--manifest", root / "android/AndroidManifest.xml",
         "--min-sdk-version", "26", "--target-sdk-version", "36", resources, "-o", base])

    proof = root / "gpui-proof"
    native = proof / "target/aarch64-linux-android/debug/libfh_gpui.so"
    compiler = run(["rustup", "which", "--toolchain", args.toolchain, "rustc"], capture=True)
    tool_bin = str(Path(compiler).parent)
    environment.update({
        "RUSTC": compiler, "RUSTDOC": str(Path(tool_bin) / "rustdoc.exe"),
        "PATH": str(ndk) + os.pathsep + tool_bin + os.pathsep + environment["PATH"],
        "CC_aarch64_linux_android": str(ndk / "aarch64-linux-android26-clang.cmd"),
        "AR_aarch64_linux_android": str(ndk / "llvm-ar.exe"),
        "CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER": str(ndk / "aarch64-linux-android26-clang.cmd"),
        "CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS": "-Clink-arg=-Wl,-z,max-page-size=16384",
    })
    if not args.skip_native:
        print("Building GPUI native library...", flush=True)
        run(["rustup", "run", args.toolchain, "cargo", "rustc", "--lib", "--locked", "--offline",
             "--target", "aarch64-linux-android", "-j", "4", "--", "-Clink-arg=-Wl,-z,defs"], cwd=proof)
    if not native.is_file():
        raise FileNotFoundError("Build the ARM64 native library before --skip-native")
    unsigned = stage / "unsigned.apk"
    shutil.copyfile(base, unsigned)
    with zipfile.ZipFile(unsigned, "a") as archive:
        for path in sorted(dex.glob("*.dex")):
            archive.write(path, path.name, compress_type=zipfile.ZIP_DEFLATED)
        archive.write(native, "lib/arm64-v8a/libfh_gpui.so", compress_type=zipfile.ZIP_STORED)
    aligned = stage / "aligned.apk"
    run([tools / "zipalign.exe", "-P", "16", "-f", "4", unsigned, aligned])
    # This generated local key is only for the debuggable preview. It is ignored
    # by Git and must never be used for production or store distribution.
    keystore = build / "preview.keystore"
    if not keystore.exists():
        run([keytool, "-genkeypair", "-keystore", keystore, "-storepass", "android",
             "-keypass", "android", "-alias", "androiddebugkey", "-dname",
             "CN=Football Heritage Debug,O=Development,C=UG", "-keyalg", "RSA",
             "-keysize", "2048", "-validity", "3650", "-noprompt"])
    output = build / "football-heritage-preview.apk"
    signer = [java, "-jar", tools / "lib/apksigner.jar"]
    run([*signer, "sign", "--ks", keystore, "--ks-key-alias", "androiddebugkey",
         "--ks-pass", "pass:android", "--key-pass", "pass:android", "--out", output, aligned])
    signature = run([*signer, "verify", "--verbose", output], capture=True)
    alignment = run([tools / "zipalign.exe", "-c", "-P", "16", "-v", "4", output], capture=True)
    elf = run([ndk / "llvm-readelf.exe", "-lW", native], capture=True)
    loads = [line.strip() for line in elf.splitlines() if line.strip().startswith("LOAD ")]
    if not loads or any(not line.endswith("0x4000") for line in loads):
        raise RuntimeError("Native LOAD segments do not all have 16 KiB alignment")
    report = {
        "artifact": str(output), "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "bytes": output.stat().st_size, "package": "com.footballheritage.app",
        "variant": "debug preview", "abi": "arm64-v8a", "min_sdk": 26, "target_sdk": 36,
        "compiler": run([compiler, "--version"], capture=True),
        "kotlin": (args.kotlin / "build.txt").read_text().strip(),
        "kotlin_stdlib": "2.4.10",
        "kotlin_stdlib_sha256": hashlib.sha256(stdlib.read_bytes()).hexdigest(),
        "d8": run([java, "-cp", args.r8, "com.android.tools.r8.D8", "--version"], capture=True),
        "d8_sha256": hashlib.sha256(args.r8.read_bytes()).hexdigest(),
        "gpui_mobile_revision": "5f6afdb570ac2d14f239c8b1e81e483392e9afdd",
        "signature_verification": signature, "zip_alignment_passed": "Verification successful" in alignment,
        "elf_load_segments": loads, "stage": str(stage),
    }
    (build / "build-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
