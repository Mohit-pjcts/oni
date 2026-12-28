import js from "@eslint/js";
import jsxA11y from "eslint-plugin-jsx-a11y";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

// Errors fail CI; warnings only show up. The dashboard is about to be redesigned, so rules that would force a
// refactor of code that is on its way out are off or only warn. Turn them back on with the new dashboard.
export default tseslint.config(
  { ignores: ["dist", "dist-test", "preview/dist", "src-tauri"] },
  { linterOptions: { reportUnusedDisableDirectives: "error" } },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  { files: ["src/**/*.{ts,tsx}"], ...jsxA11y.flatConfigs.recommended },
  { files: ["src/**/*.{ts,tsx}"], ...reactHooks.configs.flat.recommended },
  {
    files: ["src/**/*.{ts,tsx}"],
    rules: {
      // React Compiler advice, and the compiler is not used here. The code relies on "fetch when mounted", "re-seed
      // when the dialog opens" and "keep the latest callback in a ref", which work but would each need restructuring.
      "react-hooks/set-state-in-effect": "off",
      "react-hooks/refs": "off",
      "react-hooks/purity": "off",
      // Every autoFocus is on the first field of a dialog or form the user has just opened, where focus belongs.
      "jsx-a11y/no-autofocus": "off",
      // The defaults, plus ARIA's focusable separator (the pane resize handle, which the arrow keys move).
      "jsx-a11y/no-noninteractive-tabindex": ["error", { tags: [], roles: ["tabpanel", "separator"] }],
    },
  },
  {
    rules: {
      // The remaining uses are at the edges, where untyped JSON or DOM events come in.
      "@typescript-eslint/no-explicit-any": "warn",
      // A leading underscore marks a parameter that only keeps a signature compatible.
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
    },
  },
);
