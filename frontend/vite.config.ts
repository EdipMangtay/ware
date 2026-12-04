import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: './',
  build: {
    target: 'es2022',
    outDir: 'dist',
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('three.webgpu') || id.includes('three.tsl')) return 'vendor-webgpu';
          if (id.includes('postprocessing')) return 'vendor-postfx';
          if (id.includes('/three/')) return 'vendor-three';
          if (id.includes('@react-three') || id.includes('three-stdlib')) return 'vendor-r3f';
          if (id.includes('/react/') || id.includes('/react-dom/')) return 'vendor-react';
          return undefined;
        },
      },
    },
  },
  server: {
    port: 5179,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: true, ws: true },
      '/ws': { target: 'ws://127.0.0.1:8765', ws: true },
    },
  },
});
