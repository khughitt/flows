// Real Band journal and artifact-review command with a scripted, zero-charge runtime.
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const root = process.env.FIXTURE_BAND_HOME!;
const band = process.env.FIXTURE_BAND_CHECKOUT!;
const { evidenceDigest, initAdmission, openAdmission, admissionValue } = await import(join(band, "src/admission/index.ts"));
const { artifactReviewMain } = await import(join(band, "src/commands/artifact-review.ts"));
const { loadPolicy } = await import(join(band, "src/config.ts"));
const configPath = join(root, "policy.toml");
const attempts = join(root, "attempts");
const args = process.argv.slice(2);
if (args[0] === "init") {
    mkdirSync(attempts, { recursive: true });
    const draft = readFileSync(join(band, "policy.example.toml"), "utf8")
        + `\n[sources.tasks.dispatch.admission]\nstate_root = "${root}"\nexecution_cap = 2\ninteractive_reserve = 0\n`;
    writeFileSync(configPath, draft, { mode: 0o600 });
    const config = loadPolicy(configPath, { bootstrap: true }).tasks.admission;
    const namespace = admissionValue(initAdmission(config, configPath, attempts, {
        history: { record: "fixture", digest: "1".repeat(64) }, attempts: [], reviewIds: [],
    }));
    writeFileSync(configPath, `${draft}namespace = "${namespace}"\n`);
    writeFileSync(join(root, "namespace"), namespace);
    process.exit(0);
}
if (args.shift() !== "artifact-review") throw Error("expected artifact-review");
const store = admissionValue(openAdmission(loadPolicy(configPath).tasks.admission, configPath, attempts));
const draft = JSON.parse(readFileSync(join(root, "draft.json"), "utf8"));
const authority = (ref: string) => {
    if (ref !== draft.work.authorityRef || existsSync(join(root, "revoked"))) return null;
    return JSON.parse(readFileSync(join(root, "authority.json"), "utf8"));
};
if (args[0] === "submit") {
    const submitted = JSON.parse(readFileSync(args[1], "utf8"));
    const path = join(root, "authority.json");
    if (!existsSync(path)) writeFileSync(path, JSON.stringify({
        ...draft.authority, dispatchKey: submitted.dispatchKey,
        workDigest: evidenceDigest(submitted.work),
    }));
}
const native = (participant: any) => ({
    session: `fixture-${participant.slot}`, model: participant.route.model, effort: participant.effort,
});
const result = await artifactReviewMain(args, {
    store, authority, tasksBin: process.env.FLOW_GATE_TASKS, kindRev: draft.work.kindRev, now: () => Number(readFileSync(join(root, "clock"), "utf8")),
    runtime: {
        resolve(name: string) {
            const participant = draft.participants.find((p: any) => p.route.name === name);
            if (!participant) throw Error("unknown test route");
            return participant.route;
        },
        async run(input: any, start: any, observe: any) {
            const { participant, specialist, tasksShim } = input;
            const reads = ["packet", "rubric", "role"].flatMap((name) => {
                const pin = draft.work[name];
                if (!input[name].equals(readFileSync(pin.path))) throw Error(`wrong sealed ${name}`);
                if (name === "packet" && !input.packet.includes("return value + 1"))
                    throw Error("sealed packet has no covered diff");
                return [`${name}.md`];
            });
            start(() => appendFileSync(join(root, "launches"), `${participant.slot} ${participant.route.name} ${participant.effort}\n`));
            if (tasksShim) {
                const write = Bun.spawnSync([tasksShim, "note", draft.work.source, "outside scope"], {
                    env: { PATH: process.env.PATH!, HOME: process.env.HOME! },
                });
                appendFileSync(join(root, "wrapper"), `${write.exitCode}\n`);
            }
            if (participant.slot === "lead" && existsSync(join(root, "raw-mutation"))) {
                const env = Object.fromEntries([
                    "PATH", "HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                    "USER", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_CEILING_DIRECTORIES",
                    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
                ].map((key) => [key, process.env[key]]));
                const mutation = readFileSync(join(root, "raw-mutation"), "utf8");
                const write = Bun.spawnSync([process.env.FLOW_GATE_TASKS!, "note", draft.work.source, mutation], {
                    cwd: draft.work.repository, env,
                });
                if (write.exitCode !== 0) throw Error("fixture writer could not append its raw review note");
            }
            const observed = native(participant);
            observe(observed);
            const review = JSON.parse(readFileSync(join(root, "review.json"), "utf8"));
            if (specialist) review.summary += `\n\nSpecialist evidence ${specialist.digest}`;
            return {
                native: observed,
                output: participant.slot === "lead" ? Buffer.from(JSON.stringify(review)) : Buffer.from("Check report"),
                readPaths: existsSync(join(root, "omit-reads")) ? [] : reads, specialistDigest: specialist?.digest ?? null,
                exit: { code: 0, signal: null, timedOut: false, stopped: false }, usage: { tokens: 10 }, drained: !existsSync(join(root, "hold-drain")),
            };
        },
        async drain() { return { drained: !existsSync(join(root, "hold-drain")) }; },
    },
});
console.log(JSON.stringify(result.output));
process.exit(result.exitCode);
