Here are the steps on how to make a new release.

1. Create a `release-VERSION` branch from `upstream/master`.
2. Update `CHANGELOG.rst`.
3. Push the branch to `upstream`.
4. Once all tests pass, merge the PR.
5. Once the PR completes, push a new version tag in the form `vx.y.z` (for example,
   `v1.0.15`). The publishing workflow creates the GitHub Release after publishing.

If a tagged publishing run fails because the workflow needs a fix, merge the fix
and push a new version tag. Re-running the old tag uses its original workflow
and code.