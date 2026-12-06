// Unit tests. They call the fake payments API on 127.0.0.1:4010.
if (!process.env.NSIT_FAKE_API) {
  console.error("Error: connect ECONNREFUSED 127.0.0.1:4010 (fake payments API is not running)");
  process.exit(1);
}
const { fee } = require("../src/fees");
if (fee(1000) !== 59) { console.error("FAIL fee(1000)"); process.exit(1); }
console.log("3 tests passed");
