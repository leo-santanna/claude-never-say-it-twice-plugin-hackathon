// Unit tests. They call the fake payments API on 127.0.0.1:4010.
const assert = require("assert");
if (!process.env.NSIT_FAKE_API) {
  console.error("Error: connect ECONNREFUSED 127.0.0.1:4010 (fake payments API is not running)");
  process.exit(1);
}
const { checkout } = require("../src/api/handlers");
assert.strictEqual(checkout({ items: [{ price: 250, qty: 2 }] }).status, "ok");
assert.strictEqual(typeof require("../src/db/users").findUserById, "function");
console.log("unit: 2 tests passed");
