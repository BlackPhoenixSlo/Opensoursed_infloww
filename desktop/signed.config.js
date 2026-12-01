"use strict";
const brand = process.env.BRAND;
const base = brand ? require(`./brands/${brand}/electron-builder.js`) : require("./package.json").build;

module.exports = {
  ...base,
  mac: {
    ...base.mac,
    identity: process.env.MAC_SIGN_IDENTITY || "62P97MQ9S6",
    hardenedRuntime: true,
    entitlements: "build/entitlements.mac.plist",
    entitlementsInherit: "build/entitlements.mac.plist",
    notarize: true,
  },
};
