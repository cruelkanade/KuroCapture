# KuroCapture 品牌资源

用户确认粉色新月与樱花花瓣图标由本人制作，并授权公开分发母版及派生图。母版为 `kurocapture-master.png`（1536×1024），SHA-256 为 `0b485b7bb6c53522bf93328ff1241dc4e5f0600256e484c286c4f343a92705e5`。

各尺寸应用与托盘资源位于 `src/kurocapture/ui/assets/`，与 V0.1.5 检查点 `23c230a` 中的 13 个定稿图标逐字节一致。应用 SVG 在母版坐标系中重绘曲线，在带留白的正方形视口输出。托盘 SVG 简化花瓣数量以适应小图标。PNG 以 QtSvg 栅格化并保留透明背景。开发、DEB 和 README 显示同一套资源。

历史 ScreenCapture 开发图标保留为 `screencapture-legacy.svg`，仅供追溯。
