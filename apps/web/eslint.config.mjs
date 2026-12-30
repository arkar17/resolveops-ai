import nextVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

const config = [
  { ignores: [".next/**", "next-env.d.ts", "src/lib/api-types.ts", "playwright-report/**", "test-results/**"] },
  ...nextVitals,
  ...nextTypescript,
];

export default config;
