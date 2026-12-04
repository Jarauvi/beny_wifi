import { readFileSync } from "fs";
import resolve from "@rollup/plugin-node-resolve";
import terser from "@rollup/plugin-terser";

// Inline .svg files as exported strings so the card ships as a single JS file.
const svgString = {
  name: "svg-string",
  load(id) {
    if (id.endsWith(".svg")) {
      return `export default ${JSON.stringify(readFileSync(id, "utf8"))};`;
    }
    return null;
  },
};

export default {
  input: "src/beny-wifi-card.js",
  output: {
    file: "dist/beny-wifi-card.js",
    format: "es",
    sourcemap: true,
  },
  plugins: [svgString, resolve(), terser()],
};
