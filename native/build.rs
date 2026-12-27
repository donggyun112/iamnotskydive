fn main() {
    // ScreenCaptureKit's bindings need the Swift runtime that ships with macOS.
    println!("cargo:rustc-link-arg=-Wl,-rpath,/usr/lib/swift");
}
