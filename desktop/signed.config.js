"use strict";
const brand = process.env.BRAND;
const base = brand ? require(`./brands/${brand}/electron-builder.js`) : require("./package.json").build;

const identity = process.env.MAC_SIGN_IDENTITY?.trim();
if (!identity || identity === "-") throw new Error("MAC_SIGN_IDENTITY must name a Developer ID signing identity");

const credentialSets = [
  ["APPLE_ID", "APPLE_APP_SPECIFIC_PASSWORD", "APPLE_TEAM_ID"],
  ["APPLE_API_KEY", "APPLE_API_KEY_ID", "APPLE_API_ISSUER"],
  ["APPLE_KEYCHAIN_PROFILE"],
];
if (!credentialSets.some((keys) => keys.every((key) => process.env[key]?.trim()))) {
  throw new Error("macOS notarization requires Apple ID, App Store Connect API key, or keychain profile credentials");
}

module.exports = {
  ...base,
  forceCodeSigning: true,
  mac: {
    ...base.mac,
    identity,
    hardenedRuntime: true,
    entitlements: "build/entitlements.mac.plist",
    entitlementsInherit: "build/entitlements.mac.plist",
    notarize: true,
  },
};
