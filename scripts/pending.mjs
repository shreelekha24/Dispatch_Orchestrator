// Reserved commands must not imply that unimplemented features have run.
const descriptions = {
  seed: "Seed data loading",
  bench: "The 100-day benchmark",
  demo: "Cached replay mode",
};
const command = process.argv[2];
if (!(command in descriptions)) {
  console.error("Expected seed, bench, or demo.");
  process.exitCode = 1;
} else {
  console.log(`${descriptions[command]} is not implemented in the skeleton yet.`);
}
