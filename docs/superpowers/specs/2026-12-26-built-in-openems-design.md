# Built-in openEMS: design

**Why.** The full-wave check needed an openEMS that people had to download, unpack and point CopperEM to. One product is one
installation.

**What.** Every installer, the portable zip, the AppImage and the Store package contain openEMS. The full-wave panel says
"openEMS v0.37.0 built in" and is ready. *Change…* still takes another openEMS, and *Use built-in* goes back.

**Rules**

- openEMS stays a separate program (GPL-3.0): its own folder, its licences beside it, started as a process, files in between. The
  complete source of the shipped program is attached to the release.
- The version is the one the validation cases were recorded with. A new version means recording them again.
- What a computer has on its PATH never replaces the built-in one; a person's explicit choice does, until it is gone.
- An installer without openEMS, with another system's, or with one that older scripts built is refused.
- Every installer is tested by simulating a metal box, whose resonance has a formula.

**Approaches considered**

1. Our own build, one program without libraries, from pinned sources (chosen): the same source and version on Windows and Linux, and
   nothing it could mix up with the engine's libraries. Costs a long first build in CI, cached afterwards.
2. The official Windows zip: ready made, but there is none for Linux, it contains a Qt viewer and Python wheels we do not need, and
   it brings Microsoft's runtime DLLs, which the GPL's authors say not to ship with a GPL program.
3. Downloading openEMS on first use: smaller installers, but it needs the internet, can fail, and is a second installation in
   disguise.
