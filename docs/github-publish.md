# 发布到独立 KuroCapture 仓库

独立本地仓库位于 `build/github-source/KuroCapture`，发布标签为 `v0.1.6-beta.1+runtime1`。原开发仓库的 `origin` 指向上游 Kapture。

获准发布后，从开发项目根目录执行以下命令。先给 `GITHUB_OWNER` 设置自己的 GitHub 用户名或组织名。需要已登录的 GitHub CLI 和有权推送新仓库的 GitHub SSH 密钥。

```bash
(
  set -eu
  export GH_HOST=github.com
  publish_dir="$PWD/build/github-source/KuroCapture"
  github_repo="${GITHUB_OWNER:?Set the GitHub user or organization}/KuroCapture"
  github_url="git@github.com:$github_repo.git"
  tag=v0.1.6-beta.1+runtime1

  test -d "$publish_dir/.git"
  test "$(git -C "$publish_dir" rev-parse --show-toplevel)" = "$publish_dir"
  test "$(git -C "$publish_dir" rev-parse main)" = "$(git -C "$publish_dir" rev-parse "$tag^{commit}")"
  test -z "$(git -C "$publish_dir" status --porcelain)"
  test -z "$(git -C "$publish_dir" remote)"

  gh auth status --hostname github.com
  gh repo create "$github_repo" --public --description 'Screen capture and annotation for Ubuntu GNOME/X11'
  git -C "$publish_dir" remote add origin "$github_url"
  test "$(git -C "$publish_dir" remote get-url --push origin)" = "$github_url"
  git -C "$publish_dir" push -u origin main
  git -C "$publish_dir" push origin "refs/tags/$tag"

  gh release create "$tag" --repo "$github_repo" --verify-tag --latest=false \
    --title "KuroCapture $tag" --notes-file "$publish_dir/docs/github-release-draft.md"
)
```

GitHub 根据标签提供源码归档。公开二进制发布完成依赖安全与干净系统验收后，再单独上传轻量 DEB 及其 SHA-256。 [安装说明](installation.md) · [GitHub CLI 发布命令](https://cli.github.com/manual/gh_release_create)
