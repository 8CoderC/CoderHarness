# Браузерные библиотеки Qwen Lab

Для автономной проверки сцен используются файлы из [three 0.160.0](https://www.npmjs.com/package/three/v/0.160.0) под [лицензией MIT](three-0.160.0/LICENSE). В каталоге `three-0.160.0/` сохранены оригинальные `build/three.module.js`, `build/three.module.min.js`, `build/three.min.js` и JavaScript из `examples/jsm/`, включая OrbitControls, постобработку и шейдеры. Дополнительные WASM, текстуры и модели не входят в поставку. SHA-256 архива npm — `1ee2f935c4f555814b388e87b5ef78a44856bd2e9d0feb88643a6e193fb42856`.

Сборки лежат в `web/` и загружаются с локального сервера Qwen Lab.

| Библиотека | Файл в npm | SHA-256 браузерной сборки | Лицензия |
|---|---|---|---|
| [markdown-it 15.0.3](https://www.npmjs.com/package/markdown-it/v/15.0.3) | `dist/browser/markdown-it.esm.min.mjs` | `d5432491790141da046b1197353705db03264f40b5727f3b4b591f5aba193e30` | [MIT](markdown-it-15.0.3.LICENSE) |
| [@highlightjs/cdn-assets 11.12.0](https://www.npmjs.com/package/@highlightjs/cdn-assets/v/11.12.0) | `es/highlight.min.js` | `1ed8fc5256b738b8875b74e4d3f0754f60d6411fb034d618dfbc4e6e6c9999d7` | [BSD-3-Clause](highlight-11.12.0.LICENSE) |
