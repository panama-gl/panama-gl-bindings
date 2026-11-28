# panama-gl-bindings-windows-mesa

An **optional** jar containing [Mesa](https://mesa3d.org) for Windows, as built by [mmozeiko/build-mesa](https://github.com/mmozeiko/build-mesa), for both 64 bit CPUs. It lets a PanamaGL application render with a recent OpenGL (4.x compatibility profile) on any Windows computer, including those without GPU driver, whose OpenGL is limited to version 1.1 :

| Bundle | Driver | OpenGL over |
|---|---|---|
| `mesa-llvmpipe` | llvmpipe | the CPU |
| `mesa-d3d12` | d3d12 | Direct3D 12 : the GPU, or WARP (the CPU renderer of Direct3D) without GPU driver |
| `mesa-zink` | Zink | Vulkan : the Vulkan driver of the GPU, or `mesa-lavapipe` |
| `mesa-lavapipe` | lavapipe | a Vulkan driver over the CPU, used by Zink without GPU. It is loaded by the Vulkan loader (`vulkan-1.dll`), not by PanamaGL |

It contains no Java class. Each bundle is a folder of the classpath, `natives/windows-<cpu>/<bundle>/` with `<cpu>` = `x86_64` or `aarch64`, holding the DLLs and a `bundle.properties` manifest :

```properties
bundle=mesa-llvmpipe
version=26.3.1
platform=windows-x86_64
source=https://github.com/mmozeiko/build-mesa/releases/download/26.3.1/mesa-llvmpipe-x64-26.3.1.7z
# the libraries PanamaGL loads, in this order
load=opengl32.dll
# the EGL library, opened only for an EGL context
egl.library=libEGL.dll
# SHA-256 and size of each file of the bundle
file.opengl32.dll=<sha-256>
size.opengl32.dll=<bytes>
```

The OpenGL bundles also contain the EGL library of Mesa, `libEGL.dll`, named by the `egl.library` key but not in `load` : it is only opened for an EGL context (`panama-gl-wrappers-egl`), after the `opengl32.dll` of the bundle. Bundles of Vulkan drivers have an empty `load` and a `vulkan.icd` key naming the ICD manifest given to the Vulkan loader.

## Using it

Mesa is **never used unless the application asks for it** : with this jar in the classpath, PanamaGL still uses the `opengl32.dll` of Windows and its GPU driver. Mesa replaces `opengl32.dll` for the whole process, i.e. for the WGL and the GLUT contexts, when selected **before the first OpenGL call** by

* the system property `-Dpanamagl.windows.opengl=mesa-llvmpipe` (or `mesa-d3d12`, `mesa-zink`, `mesa-zink-lavapipe`),
* or the environment variable `PANAMAGL_WINDOWS_OPENGL`.

See `NativeLibLoader_windows` in `panama-gl-wrappers-windows`, which extracts the bundle with `NativeBundle` of `panama-gl-api` : the files are verified against the manifest, extracted once in a folder named after the bundle and its hash, and reused by the next runs and concurrent JVMs.

```xml
<dependency>
  <groupId>org.jzy3d</groupId>
  <artifactId>panama-gl-bindings-windows-mesa</artifactId>
  <version>1.4.2</version>
  <scope>runtime</scope>
</dependency>
```

## How the jar is built

The DLLs are not committed. `mesa_windows.py` downloads the archives of the release given by `mesa.version` in the parent `pom.xml`, checks them against [`mesa-windows.sha256`](mesa-windows.sha256), extracts them with 7-Zip and writes the bundles in `build/mesa`, which is the resource folder of this module :

```
python3 panama-gl-bindings-windows-mesa/mesa_windows.py fetch --version 26.3.1
mvn package -Dmesa.required
python3 panama-gl-bindings-windows-mesa/mesa_windows.py verify panama-gl-bindings-windows-mesa/target/panama-gl-bindings-windows-mesa-1.4.2.jar
```

`-Dmesa.required` makes the build fail if a bundle is missing, so that an empty jar is never deployed : the CI (`build-and-deploy.yml`) always builds with it. Without it, a local build produces a jar with the bundles available, possibly none.

The packaging script is tested by `test_mesa_windows.py` (`python3 -m unittest discover -s panama-gl-bindings-windows-mesa`).

### Updating Mesa

1. Change `mesa.version` in the parent `pom.xml`.
2. Run `mesa_windows.py fetch --version <version>` : it stops on archives missing from `mesa-windows.sha256` and prints their SHA-256. Check them against the release, then add them (or run with `--update-checksums`).

## Licenses

Mesa is under the [MIT license](https://docs.mesa3d.org/license.html), with some parts under other permissive licenses listed there. The llvmpipe and lavapipe drivers include [LLVM](https://llvm.org/LICENSE.txt) (Apache 2.0 with LLVM exceptions), linked statically. The build scripts are those of [mmozeiko/build-mesa](https://github.com/mmozeiko/build-mesa).
