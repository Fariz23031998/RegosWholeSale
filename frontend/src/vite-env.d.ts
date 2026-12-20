/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_PRINT_SERVICE_DOWNLOAD_URL?: string;
}

declare module "*.html?raw" {
  const content: string;
  export default content;
}

declare module "*.css?raw" {
  const content: string;
  export default content;
}
