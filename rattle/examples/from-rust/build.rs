// Builds frames/ with `cargo rattle` into a shared object, and tells Cargo to link it.
use std::{env, path::PathBuf, process::Command};

fn main() {
    let here = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let out = PathBuf::from(env::var("OUT_DIR").unwrap()).join("rattle");
    let release = env::var("PROFILE").is_ok_and(|p| p == "release");
    for watched in ["frames/Rattle.json", "frames/src"] {
        println!("cargo:rerun-if-changed={watched}");
    }
    println!("cargo:rerun-if-env-changed=RATTLE_COMPILER");

    let mut command = Command::new("cargo-rattle");
    command.args(["build", "--lib", "--shared", "--manifest-path"]);
    command.arg(here.join("frames/Rattle.json")).arg("--target-dir").arg(&out);
    if release {
        command.arg("--release");
    }
    let status = command.status().expect("could not start `cargo-rattle`: is it on PATH?");
    assert!(status.success(), "`cargo-rattle build` failed");

    let folder = out.join(if release { "release" } else { "debug" });
    println!("cargo:rustc-link-search=native={}", folder.display());
    println!("cargo:rustc-link-lib=dylib=frames");
    println!("cargo:rustc-link-arg=-Wl,-rpath,{}", folder.display());
}
