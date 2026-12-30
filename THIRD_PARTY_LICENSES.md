# Third-party licences

Checked on 2026-12-30 from the metadata of the installed packages, the lock files and the model pages. This is an overview, not legal advice. The [MIT licence](LICENSE) of this repository covers only its own code and documents, and changes nothing below. The repository contains **no** third-party source code, image or model file. The package managers and Docker download them, each with its own licence.

## Models

| Model | Licence | Use |
|---|---|---|
| [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) | MIT | Policy search. Downloaded when the API image is built, with a fixed version and checked hashes. |
| [IBM Granite 4.2 8B](https://huggingface.co/ibm-granite/granite-4.2-8b-GGUF) | Apache-2.0 | **Experimental and not connected.** Only for the optional evaluation. Never downloaded by the application. |
| [Qwen3.5 4B](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF) | Apache-2.0 | A candidate that was never run |

## Python packages

API and commerce service, with their development tools:

| Licence | Packages |
|---|---|
| MIT, MIT-0 | Most of them, such as FastAPI, Pydantic, SQLAlchemy, Alembic, MCP SDK, ONNX Runtime, PyJWT, pytest, mypy, ruff |
| BSD | Starlette, Uvicorn, httpx2, NumPy (with parts under 0BSD, MIT, Zlib and CC0), and others |
| Apache-2.0 | Qdrant client, tokenizers, gRPC, python-multipart, Prometheus client, Anthropic SDK, and others |
| **LGPL-3.0-only** | **psycopg, psycopg-binary, psycopg-pool** |
| MPL-2.0 | certifi, pathspec, and parts of tqdm |
| PSF-2.0 | typing_extensions |

## Web packages

| Licence | Packages |
|---|---|
| MIT, ISC, BSD, 0BSD, Apache-2.0 | Next.js, React, openapi-fetch, TypeScript, ESLint, Playwright and most others |
| **LGPL-3.0-or-later** | **`@img/sharp-libvips-*`**, an optional library for images that Next.js installs. The Windows and WebAssembly packages of sharp contain it too. |
| CC-BY-4.0 | caniuse-lite (data) |
| MPL-2.0 | axe-core (development only) |
| BlueOak-1.0.0, Python-2.0, CC0-1.0 | A few small development packages |

## Docker images and tools

| Image or tool | Licence of the main program |
|---|---|
| PostgreSQL | PostgreSQL License |
| Qdrant | Apache-2.0 |
| Python, Node.js | PSF License, MIT |
| uv | MIT or Apache-2.0 |
| llama.cpp (optional, not included) | MIT |

The Python, Node.js and PostgreSQL images are based on Debian, whose packages have many licences.

## What to remember

- **LGPL packages** are used without changes, as separate libraries. That is normally compatible with the MIT licence of this repository. If you **distribute built Docker images**, you also distribute these libraries, and must then follow their conditions, such as including the licence texts.
- Update this page when a dependency changes. To list the Python licences again, read the package metadata in the environment. `apps/web/package-lock.json` has the web licences.
