import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/stepwise_app/web", emptyOutDir: true, chunkSizeWarningLimit: 3000 },
});
