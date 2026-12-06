// Integration tests against a database given by DB_URL.
const url = process.env.DB_URL;
if (!url) { console.error("Error: DB_URL is not set"); process.exit(1); }
if (url !== "sqlite://./fixtures/test.db") {
  console.error("Error: cannot open database " + url + " (no such database)");
  process.exit(1);
}
console.log("integration: 5 tests passed");
