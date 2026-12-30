import js from "@eslint/js";
import sonarjs from "eslint-plugin-sonarjs";
import globals from "globals";

export default [
  { ignores: ["**/vendor/**", ".venv-test/**", "dev/**", ".playwright-mcp/**"] },
  js.configs.recommended,
  {
    files: ["custom_components/led_playlist/frontend/**/*.js"],
    languageOptions: { ecmaVersion: 2024, sourceType: "module", globals: globals.browser },
    plugins: { sonarjs },
    rules: {
      // size limits: split the function or the file rather than raising them
      "sonarjs/cognitive-complexity": ["error", 15],
      "max-lines": ["error", { max: 500, skipBlankLines: true, skipComments: true }],
      "no-unused-vars": ["error", { args: "none", caughtErrors: "none" }],
      "no-empty": ["error", { allowEmptyCatch: true }],
    },
  },
];
