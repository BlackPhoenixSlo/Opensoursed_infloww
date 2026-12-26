const FRAMEWORK_OR_CSS = /\.css$|[\\/]node_modules[\\/](next|react|react-dom|scheduler)[\\/]/;
const SMALL_BYTES = 2500;
const SMALL_SHARED_BY = 8;

function inShell(module, { chunkGraph }) {
  if (FRAMEWORK_OR_CSS.test(module.nameForCondition?.() || "")) return false;
  const chunks = [...chunkGraph.getModuleChunksIterable(module)];
  return chunks.some((c) => c.name === "app/layout")
    || (chunks.length >= SMALL_SHARED_BY && module.size() < SMALL_BYTES);
}

function shareChunks(splitChunks) {
  return {
    ...splitChunks,
    minSize: 8000,
    maxAsyncRequests: 200,
    maxInitialRequests: 200,
    cacheGroups: {
      ...splitChunks.cacheGroups,
      shell: { name: "shell", test: inShell, chunks: "all", minChunks: 1, enforce: true, priority: 50 },
    },
  };
}

module.exports = { shareChunks };
