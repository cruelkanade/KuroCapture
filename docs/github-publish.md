# 发布到独立 KuroCapture GitHub 仓库

首次发布为 `v0.1.6-beta.1` Source-only Pre-release。使用已准备好的独立本地仓库 `build/github-source/KuroCapture`。它含一个公开源码提交、`main` 分支和本地标签，使用项目身份，保留原 Kapture 的 MIT 许可与作者声明。原开发仓库的 `origin` 指向上游 Kapture。

用户授权发布后，在开发项目根目录执行以下命令。先给 `GITHUB_OWNER` 设置自己的 GitHub 用户名或组织名。命令需要已登录的 GitHub CLI 和有权推送新仓库的 GitHub SSH 密钥。

```bash
(
  set -eu
  export GH_HOST=github.com
  publish_dir="$PWD/build/github-source/KuroCapture"
  github_repo="${GITHUB_OWNER:?Set the GitHub user or organization}/KuroCapture"
  github_url="git@github.com:$github_repo.git"
  tag=v0.1.6-beta.1

  test -d "$publish_dir/.git"
  test "$(git -C "$publish_dir" rev-parse --show-toplevel)" = "$publish_dir"
  test "$(git -C "$publish_dir" rev-list --all --count)" = 1
  test "$(git -C "$publish_dir" rev-parse main)" = "$(git -C "$publish_dir" rev-parse "$tag^{commit}")"
  test -z "$(git -C "$publish_dir" status --porcelain)"
  test -z "$(git -C "$publish_dir" remote)"

  gh auth status --hostname github.com
  gh repo create "$github_repo" --public --description 'Screen capture and annotation for Ubuntu GNOME/X11'
  git -C "$publish_dir" remote add origin "$github_url"
  test "$(git -C "$publish_dir" remote get-url --push origin)" = "$github_url"
  git -C "$publish_dir" push -u origin main
  git -C "$publish_dir" push origin "refs/tags/$tag"

  gh release create "$tag" --repo "$github_repo" --verify-tag --prerelease --latest=false \
    --title 'KuroCapture v0.1.6-beta.1 (Source-only)' \
    --notes-file "$publish_dir/docs/github-release-draft.md"
)
```

GitHub 根据标签自动提供源码 ZIP 和 tar.gz。本次命令以标签和说明创建 Pre-release，二进制附件独立留待后续验收。 [GitHub Releases 文档](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases) · [GitHub CLI 发布命令](https://cli.github.com/manual/gh_release_create)
