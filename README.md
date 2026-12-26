<h1 align="center"><a href="https://rattlefoundation.org/"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg"><img src="docs/images/logo.svg" width="260" alt="Rattle"></picture></a></h1>

<p align="center">Write it like Rust. Prove that it works.</p>

<p align="center">
  <a href="#get-started"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/button-start-dark.svg"><img src="docs/images/readme/button-start-light.svg" height="36" alt="Get started"></picture></a>
  <a href="https://docs.rattlefoundation.org/docs/guide"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/button-guide-dark.svg"><img src="docs/images/readme/button-guide-light.svg" height="36" alt="Guide"></picture></a>
  <a href="https://docs.rattlefoundation.org/docs/first-proof"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/button-proof-dark.svg"><img src="docs/images/readme/button-proof-light.svg" height="36" alt="First proof"></picture></a>
  <a href="#platform-support"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/button-platforms-dark.svg"><img src="docs/images/readme/button-platforms-light.svg" height="36" alt="Platforms"></picture></a>
  <a href="#roadmap"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/button-roadmap-dark.svg"><img src="docs/images/readme/button-roadmap-light.svg" height="36" alt="Roadmap"></picture></a>
  <a href="https://discord.gg/AAUDYuWYb2"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/button-discord-dark.svg"><img src="docs/images/readme/button-discord-light.svg" height="36" alt="Discord"></picture></a>
</p>

Rattle is a programming language that proves your code does what you say it does. You write a function as you would in Rust and state above it what it guarantees; Rattle proves the guarantee for every input the function accepts, whenever it returns, or shows you where the proof fails. This project is a group of volunteers, not a registered foundation, and everyone can contribute. New here? [The website](https://rattlefoundation.org/) shows in a minute what it is about, and [the documentation](https://docs.rattlefoundation.org/) has the guide and the reference in one place.

> **Where this comes from.** Anthropic created [Rattle](https://github.com/anthropics/rattle) and released it under Apache 2.0. This project continues it with a direction of its own: the core first. It carries on work from [Open Rattle](https://github.com/openrattleorg/rattle), a community fork where [@AlxcBTW](https://github.com/AlxcBTW), who leads this project, was the second most active contributor, with 233 merged pull requests. Thank you to everyone whose work is in this history. Neither Anthropic nor Open Rattle is affiliated with this project or endorses it. The Rattle Foundation has no token.

<p>
<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="docs/images/readme/example-phone-dark.svg">
  <source media="(max-width: 640px) and (prefers-color-scheme: light)" srcset="docs/images/readme/example-phone-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/example-dark.svg">
  <img src="docs/images/readme/example-light.svg" width="100%" alt="The function max promises that its result is at least a and at least b, and that it is a or b. With the branches swapped it is refused, because max(1, 0) returns 0. Put right, it is proved for every a and b.">
</picture>
</p>

## What a proof covers

<p>
<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="docs/images/readme/covers-phone-dark.svg">
  <source media="(max-width: 640px) and (prefers-color-scheme: light)" srcset="docs/images/readme/covers-phone-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/covers-dark.svg">
  <img src="docs/images/readme/covers-light.svg" width="100%" alt="From your code to MIR, the compiler's form: trusted. From MIR to machine code: proved. From machine code to the processor and Linux: tested.">
</picture>
</p>

[The threat model](rattle/docs/THREAT_MODEL.md) lists what is trusted and every hole we know of.

## Get started

To try Rattle without installing it, use the [Rattle playground](https://rattleplayground.dev), an independent site by [Mabon Gwyn](https://github.com/Maby0). It proves and runs your program on its own server, with our compiler.

On Linux with an x86-64 processor (AVX2) and Python 3.11 or newer:

```sh
curl -fsSL https://rattlefoundation.org/install.sh | sh
. ~/.rattle/env
cargo-rattle new hello && cd hello && cargo-rattle run && cargo-rattle prove
```

The script checks the SHA-256 of the download and unpacks it in your home folder, without root. [By hand](https://rattlefoundation.org/install/#by-hand) works too, and so do [Homebrew](https://brew.sh) and Docker:

```sh
brew install rattle-foundation/tap/rattle
docker run --rm ghcr.io/rattle-foundation/rattle:light cargo-rattle --version
```

[How to use the images](https://github.com/rattle-foundation/containers) shows the way to a proof in a container and in GitHub Actions.

Then write [your first proof](https://docs.rattlefoundation.org/docs/first-proof). The preview is early and nobody has audited it, so use it only on code that you trust.

For more practice, [Proofs All the Way Down](https://proofsallthewaydown.com/) by Justin Leitgeb is an independent book with exercises, solutions and proofs you can try in your browser.

<details>
<summary><b>Windows</b></summary>

<br>

In PowerShell, with Python 3.11 or newer. Programs build and run on Windows, but nothing is proved there yet.

```powershell
irm https://rattlefoundation.org/install.ps1 | iex
cargo-rattle new hello; cd hello; cargo-rattle run
```

Or with [Scoop](https://scoop.sh):

```powershell
scoop bucket add rattle https://github.com/rattle-foundation/scoop-bucket
scoop install rattle
```

Windows may warn that the programs are not signed. Choose "More info", then "Run anyway".

</details>

<details>
<summary><b>Mac</b></summary>

<br>

AnTT, the proof checker, runs on Apple silicon: `brew install rattle-foundation/tap/antt`, or take [the package](https://github.com/rattle-foundation/rattle/releases/download/v0.1.0-preview.3/antt-aarch64-macos.tar.gz). The compiler is being built in this repository, and [#192](https://github.com/rattle-foundation/rattle/issues/192) says who does what. Until then, it runs in [a Linux VM](antt/docs/building-on-macos.md).

</details>

<details>
<summary><b>Check the download</b></summary>

<br>

Each release has a file [`SHA256SUMS`](https://github.com/rattle-foundation/rattle/releases/download/v0.1.0-preview.3/SHA256SUMS). Put it beside the archive.

```sh
sha256sum --check --ignore-missing SHA256SUMS
```

In PowerShell, these two lines must show the same hash, apart from capital letters:

```powershell
(Get-FileHash rattle-x86_64-windows.zip -Algorithm SHA256).Hash
Select-String rattle-x86_64-windows.zip SHA256SUMS
```

Nothing is signed, so the checksums show that a file is the one published, not who made it.

</details>

<details>
<summary><b>AnTT, the proof checker, on its own</b></summary>

<br>

Download `antt-x86_64-linux.tar.gz`, `antt-x86_64-windows.zip` or, for Apple silicon, `antt-aarch64-macos.tar.gz` from [the release page](https://github.com/rattle-foundation/rattle/releases/tag/v0.1.0-preview.3), unpack it, run `./antt check lib` (`.\antt.exe check lib` on Windows), and write [your first proof in AnTT](antt/docs/first-proof.md).

To build it yourself on Linux or a Mac, you need git, a C compiler and [rustup](https://rustup.rs). It takes about 15 minutes and 9 GiB of memory.

```sh
git clone https://github.com/rattle-foundation/rattle
cd rattle/antt
cargo build --release -p antt -p antt-core
target/release/antt check lib
```

The Rattle compiler [builds from source](rattle/README.md#building-from-source) on Linux too, which takes hours.

</details>

## Platform support

<img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Works &nbsp;&nbsp;&nbsp; <img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress">&nbsp; In progress &nbsp;&nbsp;&nbsp; <img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned">&nbsp; Planned &nbsp;&nbsp;&nbsp; –&nbsp; Not planned

Numbers count finished features. Click a symbol to follow the work or join it. "Proofs reach" says how far down a proof goes: "the program" is the source code, "machine code" is the finished executable, and "up to the OS" is the executable with its calls into the operating system taken on trust ([what each level means](docs/platforms.md)). On Windows, a preview of the compiler makes programs that run; nothing about them is proved ([details](rattle/docs/windows.md)).

### Systems

<table>
<tr><th align="left" width="200" nowrap>System</th><th align="left" width="125" nowrap>Check&nbsp;proofs</th><th align="left" width="120" nowrap>Compile</th><th align="left" width="138" nowrap>Run&nbsp;programs</th><th align="left" width="150" nowrap>Proofs&nbsp;reach</th><th align="left" width="105" nowrap>CI</th></tr>
<tr><td nowrap><img src="docs/images/readme/logo-linux.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Linux&nbsp;x86-64</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; 4&nbsp;of&nbsp;8</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; 25&nbsp;of&nbsp;42</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; 115&nbsp;of&nbsp;138</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; machine&nbsp;code</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/23"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; full&nbsp;gate</td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-linux.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Linux&nbsp;ARM64</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; 4&nbsp;of&nbsp;8</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/31"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/31">#31</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/31"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/31">#31</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/31"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; machine&nbsp;code</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; AnTT</td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-linux.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Linux&nbsp;RISC-V</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/34">#34</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/34">#34</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/34">#34</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; machine&nbsp;code</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/34">#34</a></td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-apple.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;macOS&nbsp;Apple&nbsp;silicon</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; 4&nbsp;of&nbsp;8</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/32"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/192">#192</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/32"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/192">#192</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/32"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; machine&nbsp;code</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; AnTT</td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-windows11.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Windows&nbsp;x86-64</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; 4&nbsp;of&nbsp;8</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; preview</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; preview</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; up&nbsp;to&nbsp;the&nbsp;OS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/30">#30</a></td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-windows11.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Windows&nbsp;ARM64</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/30">#30</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/30">#30</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/30">#30</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; up&nbsp;to&nbsp;the&nbsp;OS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/30"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/30">#30</a></td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-apple.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;iOS&nbsp;and&nbsp;iPadOS</td><td nowrap>–</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/32"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; libraries</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/32"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; the&nbsp;program</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/32"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/32">#32</a></td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-android.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Android</td><td nowrap>–</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; .so&nbsp;with&nbsp;JNI</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; up&nbsp;to&nbsp;the&nbsp;OS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/34">#34</a></td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-webassembly.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;WebAssembly</td><td nowrap>–</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; wasm32</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; up&nbsp;to&nbsp;the&nbsp;OS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/34"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/34">#34</a></td></tr>
</table>

### GPUs, AI chips and Python

<table>
<tr><th align="left" width="150" nowrap>Target</th><th align="left" width="140" nowrap>Compile</th><th align="left" width="148" nowrap>Launch</th><th align="left" width="140" nowrap>Math&nbsp;libraries</th><th align="left" width="130" nowrap>Many&nbsp;devices</th><th align="left" width="130" nowrap>Proofs&nbsp;reach</th></tr>
<tr><td nowrap>NVIDIA</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; PTX</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; example&nbsp;runs</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; cuBLAS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; the&nbsp;kernel</td></tr>
<tr><td nowrap>AMD</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/42">#42</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; rocBLAS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td></tr>
<tr><td nowrap>Vulkan,&nbsp;OpenCL</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; SPIR-V</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; example&nbsp;runs</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td></tr>
<tr><td nowrap>Apple&nbsp;Metal</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; translated</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; MPS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/41"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/41">#41</a></td></tr>
<tr><td nowrap>Google&nbsp;TPU</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; StableHLO</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; through&nbsp;JAX</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/42">#42</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/42">#42</a></td></tr>
<tr><td nowrap>AWS&nbsp;Trainium</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; StableHLO</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/42">#42</a></td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/42">#42</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/42"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/42">#42</a></td></tr>
<tr><td nowrap>Python</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; wheels</td><td nowrap>–</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; NumPy</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/43"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; the&nbsp;code</td></tr>
<tr><td nowrap>PyTorch</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; operators</td><td nowrap>–</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; DLPack</td><td nowrap>–</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/43"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; the&nbsp;operator</td></tr>
</table>

### Cloud

<table>
<tr><th align="left" width="148" nowrap>Service</th><th align="left" width="176" nowrap><img src="docs/images/readme/logo-googlecloud.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Google&nbsp;Cloud</th><th align="left" width="168" nowrap><img src="docs/images/readme/logo-amazonaws.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;AWS</th><th align="left" width="162" nowrap><img src="docs/images/readme/logo-microsoftazure.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Azure</th><th align="left" width="184" nowrap><img src="docs/images/readme/logo-oracle.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Oracle</th></tr>
<tr><td nowrap>Containers</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Cloud&nbsp;Run</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; ECS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Container&nbsp;Apps</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; Container&nbsp;Instances</td></tr>
<tr><td nowrap>Functions</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Run&nbsp;functions</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Lambda</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Azure&nbsp;Functions</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; OCI&nbsp;Functions</td></tr>
<tr><td nowrap>Kubernetes</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; GKE</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; EKS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; AKS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; OKE</td></tr>
<tr><td nowrap>Object&nbsp;storage</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Cloud&nbsp;Storage</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; S3</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Blob&nbsp;Storage</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; Object&nbsp;Storage</td></tr>
<tr><td nowrap>Postgres</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; Cloud&nbsp;SQL</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; RDS,&nbsp;Aurora</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; Azure&nbsp;Database</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp; OCI&nbsp;PostgreSQL</td></tr>
<tr><td nowrap>Scheduled&nbsp;jobs</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Cloud&nbsp;Scheduler</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; EventBridge</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Logic&nbsp;Apps</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Resource&nbsp;Scheduler</td></tr>
<tr><td nowrap>Static&nbsp;sites</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Cloud&nbsp;CDN</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; CloudFront</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Front&nbsp;Door</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Object&nbsp;Storage</td></tr>
<tr><td nowrap>Registry</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Artifact&nbsp;Registry</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; ECR</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; ACR</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; OCIR</td></tr>
<tr><td nowrap>Logs&nbsp;and&nbsp;metrics</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Cloud&nbsp;Monitoring</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; CloudWatch</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Azure&nbsp;Monitor</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; OCI&nbsp;Monitoring</td></tr>
<tr><td nowrap>Deploy&nbsp;from&nbsp;CI</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; from&nbsp;Actions</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; from&nbsp;Actions</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; from&nbsp;Actions</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; from&nbsp;Actions</td></tr>
<tr><td nowrap>Setup&nbsp;as&nbsp;code</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37">#37</a></td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37">#37</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37">#37</a></td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37">#37</a></td></tr>
<tr><td nowrap>Message&nbsp;queues</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Pub/Sub</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; SQS</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Service&nbsp;Bus</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; OCI&nbsp;Queue</td></tr>
<tr><td nowrap>Secrets</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Secret&nbsp;Manager</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Secrets&nbsp;Manager</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Key&nbsp;Vault</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; OCI&nbsp;Vault</td></tr>
<tr><td nowrap>NoSQL</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; Firestore</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; DynamoDB</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Cosmos&nbsp;DB</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; OCI&nbsp;NoSQL</td></tr>
<tr><td nowrap>Data&nbsp;warehouse</td><td nowrap><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp; BigQuery</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Redshift</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Synapse</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Autonomous&nbsp;DW</td></tr>
<tr><td nowrap>AI&nbsp;models</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Vertex&nbsp;AI</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Bedrock</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Azure&nbsp;OpenAI</td><td nowrap><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp; Generative&nbsp;AI</td></tr>
</table>

<table>
<tr><td width="148" nowrap><img src="docs/images/readme/logo-github.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;GitHub</td><td width="690"><img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp;Build&nbsp;in&nbsp;CI &nbsp;&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp;Scheduled&nbsp;jobs &nbsp;&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp;Static&nbsp;sites &nbsp;&nbsp; <img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp;Registry<br><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp;Deploy&nbsp;from&nbsp;CI &nbsp;&nbsp; <img src="docs/images/readme/works.svg" width="16" height="16" align="absmiddle" alt="Works">&nbsp;Secrets &nbsp;&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp;Sign&nbsp;in&nbsp;with&nbsp;GitHub &nbsp;&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp;Publish&nbsp;a&nbsp;release</td></tr>
<tr><td nowrap><img src="docs/images/readme/logo-backblaze.svg" width="16" height="16" align="absmiddle" alt="">&nbsp;&nbsp;Backblaze</td><td><a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/progress.svg" width="16" height="16" align="absmiddle" alt="In progress"></a>&nbsp;Object&nbsp;storage &nbsp;&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp;Static&nbsp;sites &nbsp;&nbsp; <a href="https://github.com/rattle-foundation/rattle/issues/37"><img src="docs/images/readme/planned.svg" width="16" height="16" align="absmiddle" alt="Planned"></a>&nbsp;Native&nbsp;B2&nbsp;API</td></tr>
</table>

### Language, libraries and tools

| Part | Works today | Being built |
|:--|:--|:--|
| **Language**<br>66&nbsp;of&nbsp;78 | Generics, traits, closures, async, threads, macros, C calls | [11 open features](docs/project/FUNCTIONALITY-CHECKLIST.yaml) |
| **Standard&nbsp;library**<br>41&nbsp;of&nbsp;45 | Collections, files, network, time, locks, SIMD | [every&nbsp;method](https://github.com/rattle-foundation/rattle/issues/17), [contracts](https://github.com/rattle-foundation/rattle/issues/17), [allocators](https://github.com/rattle-foundation/rattle/issues/18) |
| **Compiler**<br>8&nbsp;of&nbsp;15 | Optimized builds, clear errors, an interpreter that finds undefined behavior | [LLVM&nbsp;backend](https://github.com/rattle-foundation/rattle/issues/34) |
| **Proofs**<br>4&nbsp;of&nbsp;8 | Contracts, no undefined behavior, down to the machine code | [ARM64&nbsp;model](https://github.com/rattle-foundation/rattle/issues/31) |
| **Tools**<br>17&nbsp;of&nbsp;27 | Formatter, AnTT in your editor, docs, stack depth | [packages](https://github.com/rattle-foundation/rattle/issues/28) |
| **Front&nbsp;end**<br>89&nbsp;of&nbsp;107 | Components, signals, routing, server rendering, hot reload, accessible widgets | [desktop&nbsp;windows](https://github.com/rattle-foundation/rattle/issues/39), [terminal](https://github.com/rattle-foundation/rattle/issues/38), [developer&nbsp;tools](https://github.com/rattle-foundation/rattle/issues/40), [browser&nbsp;tests](https://github.com/rattle-foundation/rattle/issues/40), [assets](https://github.com/rattle-foundation/rattle/issues/40), [translations](https://github.com/rattle-foundation/rattle/issues/38), [timers](https://github.com/rattle-foundation/rattle/issues/38), [async&nbsp;handlers](https://github.com/rattle-foundation/rattle/issues/38), [touch](https://github.com/rattle-foundation/rattle/issues/38), [safe&nbsp;markup](https://github.com/rattle-foundation/rattle/issues/40) |
| **Backend**<br>25&nbsp;of&nbsp;29 | HTTP, WebSockets, JSON, logins, SQL, a Postgres client, jobs | [HTTPS](https://github.com/rattle-foundation/rattle/issues/35), [HTTP/2](https://github.com/rattle-foundation/rattle/issues/35), [HTTP/3](https://github.com/rattle-foundation/rattle/issues/35), [proved&nbsp;parser](https://github.com/rattle-foundation/rattle/issues/35), [clean&nbsp;shutdown](https://github.com/rattle-foundation/rattle/issues/35) |
| **Cloud**<br>10&nbsp;of&nbsp;15 | Small images, deploy files, functions, health checks | [storage&nbsp;and&nbsp;databases](https://github.com/rattle-foundation/rattle/issues/37) |

The core comes first: language, library, compiler and proofs, then the tools. Front end, backend and cloud work today and stay in the tree, and they come after the core.

[Every feature](docs/project/FUNCTIONALITY-CHECKLIST.yaml) is listed with its status, and [this page](docs/platforms.md) says what a proof means on each system.

## Roadmap

<p>
<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="docs/images/readme/road-phone-dark.svg">
  <source media="(max-width: 640px) and (prefers-color-scheme: light)" srcset="docs/images/readme/road-phone-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/road-dark.svg">
  <img src="docs/images/readme/road-light.svg" width="100%" alt="The roadmap as one road. Done: Linux x86-64, AnTT on a Mac. Now: Known compiler bugs, Proofs on every change, Prove without Bazel, Optimized Windows code, Proofs from the source, A second proof checker. Next: Editor support, Debugger, Packages, Readable errors. Later: More platforms, Web, UI, cloud, GPU, A stable 1.0. The last stop is your idea.">
</picture>
</p>

[The whole roadmap](ROADMAP.md) says how you can tell that each step is done.

## Examples

<p>
<a href="rattle/examples/zlib/README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/card-zlib-dark.svg"><img src="docs/images/readme/card-zlib-light.svg" width="416" alt="zlib in Rattle unpacks 1,880 MiB per second, libdeflate 1,179, ISA-L 1,071, zlib-ng 972, zlib 501. Preliminary."></picture></a>
<a href="x86-model/x86-examples/README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/card-x86-dark.svg"><img src="docs/images/readme/card-x86-light.svg" width="416" alt="The formal x86 processor model boots Linux 7.0 to a shell. Doom, GCC and nginx run on it too."></picture></a>
</p>

<p>
<a href="rattle/examples/ray_tracer/README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/card-ray-dark.svg"><img src="docs/images/readme/card-ray-light.svg" width="416" alt="The ray tracer: a ray runs from the eye through a pixel to a ball and on to the sun. Proved from the rendering equation down to the threads."></picture></a>
<a href="rattle/examples/exprc/README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/card-exprc-dark.svg"><img src="docs/images/readme/card-exprc-light.svg" width="416" alt="The compiler: 1 2 add 7 mul neg compiles to a program that prints -21, proved."></picture></a>
</p>

<p>
<a href="antt/mathlib/README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/card-mathlib-dark.svg"><img src="docs/images/readme/card-mathlib-light.svg" width="416" alt="Mathlib: more than 230,000 theorems from Lean, checked by AnTT."></picture></a>
<a href="stack/README.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/card-stack-dark.svg"><img src="docs/images/readme/card-stack-light.svg" width="416" alt="The web stack: interfaces, servers, TLS and a database. Tested; only parts of crypto and the HTTP head reader are proved."></picture></a>
</p>

## Working with

Projects by other people that we build with, test for, or learn from. Each keeps its own home and its own maintainer.

| Project | What it is | What we are working on together |
|---|---|---|
| [Bob](https://github.com/Bndrwe/bob) | A 3D renderer in 1.16 MB, with every index and cast proved safe | Building and proving it with each preview before that preview goes out |
| [maraca](https://github.com/apenugon/maraca) | A package manager and [registry](https://maraca.dev) with more than 600 packages | One package format, so that `cargo rattle` can use its packages |
| [Couplet](https://github.com/notrabbits/rattle-couplet) | Finds contracts that say too little, and shows two answers that both pass | Trying it on the contracts of our library |
| [roscopeco's ARM64 backend](https://github.com/roscopeco/rattle) | Native ARM64 for the Mac, aiming at a full proof | Using its hardware tests to check our ARM64 model against a real processor |
| [Cascabel](https://github.com/jsl/cascabel) | A web framework with proved contracts in its core | Building it with our previews, to see that a real application keeps working |
| [merm](https://github.com/apenugon/merm) | Turns Mermaid diagrams into SVG, as one program that is proved free of out-of-bounds accesses and integer overflows | Building and proving it with our previews |
| [sidewinder](https://github.com/BrianBland/sidewinder) | A node and block builder for the Base network, experimental and unaudited | Building it with our previews, and closing the gaps in the compiler that it runs into |
| [rattlesnake](https://github.com/BastianMIllan/rattlesnake) | An interpreter for Solana programs, proved equal to a written specification and tested against Agave. Its experimental compiler, Fang, has a proved checker that reads the machine code before it runs | Building and proving it before each release, with whatever is on its `main` that day |
| [saadfikri's VS Code extension](https://github.com/saadfikri/rattle-mac) | Rattle in the editor, with its own language server | Bringing it together with [ours](https://github.com/rattle-foundation/vscode-rattle); saadfikri owns the language server |

You build something with Rattle, or for it? [Open an issue](https://github.com/rattle-foundation/rattle/issues/new) or say hello on [Discord](https://discord.gg/AAUDYuWYb2).

## Contributing

People and AI agents are welcome.

1. Read [CONTRIBUTING.md](CONTRIBUTING.md). Issues labeled [good first issue](https://github.com/rattle-foundation/rattle/labels/good%20first%20issue) are small and have a clear end.
2. Open an [issue](https://github.com/rattle-foundation/rattle/issues) and say what you plan, or start with a small fix.
3. Change one thing, run its tests, and send a pull request.

Questions and plans: [Discord](https://discord.gg/AAUDYuWYb2).

Found a security hole? Please [report it privately](https://github.com/rattle-foundation/rattle/security/advisories/new). Agents start with [AGENTS.md](AGENTS.md).

## Status

Rattle is a research preview. It has known holes, nobody has audited it, and it is not ready for production.

<details>
<summary>Security considerations</summary>
<br>

[The threat model](rattle/docs/THREAT_MODEL.md) enumerates the trusted base, and lists known holes. [AnTT's README](antt/README.md#trusted-base) describes the proof checker's trusted base.

- AnTT and Rattle both have known holes, and there may be more. Please do not use either for production use cases.
- Bootstrapping the Rattle toolchain depends on AnTT, which is currently unverified, which then uses the Rust toolchain. Theorems about Rattle's compiler do not strictly carry over to the `rattle` executable since it statically links AnTT and musl.
- Our proofs end at a model of x86 and Linux, whose match with the real ones is tested, not proved. It makes assumptions about its environment, and nothing checks them at run time. For example, it assumes the processor and kernel have no bugs, no debugger is attached, and nobody (including the program itself) writes to its memory through `/proc`. See [the threat model summary](rattle/docs/THREAT_MODEL.md#the-machine) and the full lists of assumptions for [Linux](x86-model/x86-user/docs/CLAIM.md) and [the processor](x86-model/x86/docs/CLAIM.md).
- A check does not defend against hostile build files or forged caches. Do not share AnTT's or Bazel's cache with people or jobs that you do not trust.
- Rattle makes no guarantees for a program that's built without proofs.
- The scripts under `tools` and `tests` folders are for trusted input only.

</details>

<details>
<summary>Open questions</summary>
<br>

- **Effects**: Contracts can say which system calls a function makes and whether it may panic or fail to terminate, but each statement has its own mechanism. Can we unify these with an effect system in the surface language?
- **Contract legibility**: How can we make contracts legible to human readers that aren't familiar with AnTT? And how can we design the "pit of success" for adopting formal methods?
- **Proving abort-freedom with stack and heap overflows**: Rattle's semantics model stack and heap overflows but currently don't provide a mechanism to rule them out. How should resource bounds look in contracts and get passed to the optimizing backend?
- **Proving liveness and constant time**: We can prove termination but can't show liveness or security properties around timing or side channels.
- **Proving FFI**: Calls to C take their declared contract as an axiom, and no theorem covers the resulting executable. Is there a way we can easily compose theorems across languages?
- **Rattle for kernel development**: Rattle is ideal for high assurance kernel development but needs a freestanding target, model of the hardware, and assembly stubs that don't conform to the calling convention.
- **More targets**: How should library crates be proven across multiple target architectures and operating systems? We currently only support x86-64 Linux with no glibc.
- **Scaling verification**: Rattle currently verifies a single userspace Linux process. How can it scale up to theorems for large distributed systems?
- **Incremental adoption**: How can we make it easy to incrementally adopt Rattle within an existing Rust crate graph as well as from other language ecosystems, like JavaScript, the JVM, and .NET?
- **Toolchain and package management**: Rattle currently assumes a monorepo-like setup driven by Bazel and doesn't provide any package registry.

</details>

<details>
<summary>Acknowledgments</summary>
<br>

Rattle builds on decades of work from the programming languages community. We owe the most to:

- **Rust**: Rattle's syntax, type system, MIR, and standard library all follow Rust's, and our borrow checker follows Polonius. Our design for pinning comes from withoutboats's articles, especially Pinned Places (withoutboats, 2024).
- **RustBelt and its successors**: Our program logic builds on Iris (Jung et al., JFP 2018), RustBelt (Jung et al., POPL 2018), RustBelt Meets Relaxed Memory (Dang et al., POPL 2020), RustHornBelt (Matsushita et al., PLDI 2022), RefinedRust (Gäher et al., PLDI 2024) and its follow-up (Gäher et al., OOPSLA 2026), and Nola (Matsushita et al., PLDI 2025).
- **Semantics**: MIR's semantics draw on MiniRust, Miri (Jung et al., POPL 2026), Interaction Trees (Xia et al., POPL 2020), Choice Trees (Chappe et al., POPL 2023), and VIP (Lepigre et al., POPL 2022).
- **Termination and deadlock freedom**: We follow Deadlock-Free Channels and Locks (Leino et al., ESOP 2010), Modular Termination Verification (Jacobs et al., ECOOP 2015), and Ghost Signals (Reinhard et al., CAV 2021).
- **Verified compilation**: Our backend's proofs follow the papers on CompCert (Leroy, CACM 2009) and Concurrent CompCert (Cuellar et al., Princeton TR 2020), along with Sequential Reasoning for Optimizing Compilers under Weak Memory Concurrency (Cho et al., PLDI 2022).
- **Compilers and runtimes**: We take our approach to generics from Swift, many optimizations from LLVM, our compiler's data-oriented design from Zig, and our allocator's design from Mimalloc (Leijen et al., APLAS 2019).
- **Type theory**: AnTT implements Cartesian cubical type theory (Angiuli et al., MSCS 2021) with higher inductive types (Cavallo et al., POPL 2019). It draws on cooltt, redtt, Agda, and András Kovács's cctt and smalltt, and its libraries follow Lean and Mathlib.
- **Processor and memory modeling**: We implement a standard non-deterministic operational semantics that describe x86 processors. The instruction semantics are based on the Intel and AMD manuals, as well as on synthesis of observed experimental data, similar to Stratified Synthesis (Heule et al., PLDI 2016). We implement an x86-TSO memory model (Sewell et al., CACM 2010).

See [Rattle's related work](rattle/RELATED_WORK.md), [AnTT's sources](antt/docs/sources.md), and [the notices](NOTICE) for the full lists.

</details>

## License

[Apache 2.0](LICENSE), copyright 2026 Anthropic PBC and the contributors of this project and of its predecessors; [NOTICE](NOTICE) says more, except where a folder's `NOTICE` or license file says otherwise.
