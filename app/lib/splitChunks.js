const FRAMEWORK_OR_CSS = /\.css$|[\\/]node_modules[\\/](next|react|react-dom|scheduler)[\\/]/;

function inShell(module, { chunkGraph }) {
  if (FRAMEWORK_OR_CSS.test(module.nameForCondition?.() || "")) return false;
  for (const c of chunkGraph.getModuleChunksIterable(module)) {
    if (c.name === "app/layout") return true;
  }
  return false;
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
