# Record a gate on a disposable task

Type: guide; document types 1. Run this Linux shell example from the flows
checkout with the README's virtual environment active and a built `tasks`
executable on PATH. It uses an empty home for the project registry. The
temporary directory, including the example repository, is removed on exit.

```sh
(
  set -eu
  demo=$(mktemp -d)
  trap 'rm -rf -- "$demo"' EXIT
  mkdir "$demo/home" "$demo/project" "$demo/bin"
  ln -s "$(command -v tasks)" "$demo/bin/tasks"
  env -i HOME="$demo/home" PATH="$VIRTUAL_ENV/bin:$demo/bin:/usr/bin:/bin" \
    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    GIT_AUTHOR_NAME=Demo GIT_AUTHOR_EMAIL=demo@example.invalid \
    GIT_COMMITTER_NAME=Demo GIT_COMMITTER_EMAIL=demo@example.invalid \
    sh -eu -s -- "$PWD/bin" "$demo/project" <<'REPLAY'
flows_bin=$1
cd "$2"
git init -q
test "$(git rev-parse --show-toplevel)" = "$(pwd -P)"
test "$(git rev-parse --absolute-git-dir)" = "$(pwd -P)/.git"
git commit -q --allow-empty -m 'Start example'
tasks init --prefix demo
record=$(tasks add "Demonstrate a gate" --process direct --json)
id=$(echo "$record" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
note="gate: scoped — adopted"
"$flows_bin/flow-state" check "$id" "$note"
tasks note "$id" "$note"
"$flows_bin/flow-state" "$id" --json
REPLAY
)
```

Look for `scoped` from the pre-write check, then `"state": "scoped"` and an
empty inconsistency in the final JSON. The first result predicts the state. The
second derives the state from the note stored on the generated task.
