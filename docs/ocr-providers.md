# OCR 引擎与接入

设置的「OCR」页可选择 Tesseract、RapidOCR、外部本地 OCR、本地模型 API 或云端模型 API。截图与长截图编辑器的 OCR 按钮和默认 Shift+C 打开同一个结果窗口，可快速换引擎。默认使用 Tesseract，并按原逻辑尝试识别。其他引擎需点击「识别」，API 还会请求确认实际目标。结果可以编辑、复制、取消并重新识别。

## 接口与生命周期

`OcrEngine` 接收 BGR uint8 图像和识别参数。识别回传 `Future[OcrResult]`，包含正文、可用时的像素框和置信度、总耗时、可用时的加载耗时及引擎标识。`probe()` 检查运行环境或接口能力，`cancel()` 取消在途任务，`close()` 释放任务和进程。新增后端应实现这个接口并通过 `make_engine()` 注册。

调用方只提供标注与遮挡后的最终合成像素。每次识别持有独立的 BGR 副本，图像无需临时文件。输入最多 800 万像素且任一边不超过 8192 像素。适配器使用原尺寸 PNG。Tesseract 增强模式与模型内部预处理由各引擎明确处理。选择框和置信度只在后端确实提供时返回。视觉模型提供正文，适配器保留段落换行并将响应作为纯文本。

可选引擎在点击识别或探测时才派生子进程，通过 stdin/stdout 传输 JSON。可选引擎和 Tesseract 共用有界管道，输入最多 34 MiB，标准输出最多 2 MiB。父进程在超时、取消或退出时回收进程组。RapidOCR 每次请求结束后释放模型和显存。Python 包及模型由用户准备，KuroCapture 启动时无需加载推理环境。

## Tesseract

Ubuntu 上的 `tesseract --list-langs` 可检查实际安装语言。OCR 设置页也会在打开后显示检测结果。已有语言、超时及快速／增强模式继续有效。缺少本机语言包时，在结果窗可改选已安装语言。

## RapidOCR 与 ONNX Runtime

为可选后端准备独立 Python 3.10 虚拟环境，将解释器绝对路径填入「配置推理环境」。当前适配器面向 RapidOCR 3.4.x。以下 CPU 配置可供授权安装后验证，其运行组合尚未在本机实测。CUDA 环境应使用与设备、CUDA 和 cuDNN 匹配的 GPU 版，并避免在同一模型环境混装 CPU 和 GPU 两个 Runtime 包。 [RapidOCR 安装与运行](https://rapidai.github.io/RapidOCRDocs/v3.4.5/install_usage/rapidocr/usage/) · [ONNX Runtime CUDA 说明](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html)

```bash
python3.10 -m venv ~/Code/kurocapture-rapidocr
~/Code/kurocapture-rapidocr/bin/python -m pip install 'rapidocr==3.4.5' 'onnxruntime==1.20.1'
```

模型目录与截图、缓存、备份独立。配置一个本地 JSON 清单，按实际模型修改相对路径和输入形状。方向分类可关闭，当前 3.4.x 适配仍要求分类模型文件存在，避免初始化回落至在线资源。

```json
{
  "det": "ppocr_det.onnx",
  "rec": "ppocr_rec.onnx",
  "cls": "ppocr_cls.onnx",
  "dictionary": "characters.txt",
  "rec_shape": [3, 48, 320],
  "use_cls": true
}
```

清单项必须在指定模型目录内。检测支持兼容的 PaddleOCR DB 系列导出，识别使用兼容 CTC 输出与字典，分类使用文本方向分类模型。检查可执行环境、ONNX Runtime 实际会话、NCHW float 输入、各阶段输出维度、识别输入形状与静态类别数，再创建引擎。用「测试合成图片」确认模型在真实输入上可以工作。自动设备可选用可用 CUDA，否则使用 CPU。显式 GPU 在环境无法启用 CUDA 时报告错误。进程初始化 Runtime 时禁用其遥测。 [RapidOCR 3.4.5 参数](https://rapidai.github.io/RapidOCRDocs/v3.4.5/install_usage/rapidocr/parameters/)

## 外部本地 OCR

解释器可留空以直接运行一个可执行程序，或填写独立环境里的 `bin/python` 并另填 Python 脚本。两条路径使用独立参数传给子进程。模型参数填写 JSON 对象。保存配置表示授权当前程序在用户发起检测或识别时执行。适配器拥有当前账号权限，应只配置可信程序。

每次启动读取 stdin 到 EOF，处理一个 UTF-8 JSON 请求，stdout 只写一个 UTF-8 JSON 回复，完成后退出。探测请求有 `schema: 1`、`action: "probe"`、`parameters`。识别时 `action` 为 `"recognize"`，加上 `image`（无数据 URL 前缀的 Base64 PNG）、`languages`、`mode` 与 `psm`。后两个参数由适配器决定是否使用。

```json
{
  "ok": true,
  "text": "first line\nsecond line",
  "words": [{"text": "first", "bounds": [10, 4, 60, 25], "confidence": 95.0}],
  "load_ms": 24.7
}
```

`words` 与 `load_ms` 可省略。框为输入图的左闭右开物理像素坐标，置信度范围为 0 至 100。探测成功可回复 `{"ok": true}`。识别失败可回复 `{"ok": false, "code": "inference"}`，上层显示预定义状态。适配器可将受控诊断写到 stderr，KuroCapture 不采集其正文。 [Tesseract 参考适配器](../examples/ocr_adapter.py)

## 本地和远程视觉接口

先在 OCR 页面选择对应接口类型，再新增配置名、Base URL、模型、超时及可选密钥。Base URL 应含服务所要求的公共前缀，例如本地服务 `http://127.0.0.1:11434/v1` 或 `http://127.0.0.1:1234/v1`。连接测试发出 `GET {base}/models`，只证明服务及列表情况。图像能力通过用户主动发起的合成图识别测试确认。识别使用 `POST {base}/chat/completions` 和 PNG Base64 data URL，并只读取一个纯文本转录结果。Ollama 等本机服务仍可能向远端转发。 [Ollama 兼容 API](https://docs.ollama.com/api/openai-compatibility) · [LM Studio 兼容 API](https://lmstudio.ai/docs/developer/openai-compat) · [视觉 API 格式](https://developers.openai.com/api/docs/guides/images-vision)

远程接口使用经过系统验证的 HTTPS。HTTP 仅用于本地类型的回环地址。处理器只向已确认的配置地址发送认证信息，无自动重定向、代理发现、重试或后端回退。取消会关闭本地请求，服务端已经接受的任务仍可能继续处理并计费。

多个接口的元数据保存在应用 XDG 配置目录的 `ocr.json`，普通设置存默认选择，普通配置备份不包含凭据。libsecret 向系统 Secret Service 存取密钥，程序配置或存储状态可用单独会话密钥作为备用。密钥绑定到配置身份和服务 Base URL。更换地址需确认，新地址使用独立的凭据记录。删除配置或清除密钥会请求系统密钥环删除旧条目，并显示无法确认删除的情况。 [Secret Service 查找属性](https://specifications.freedesktop.org/secret-service/latest/lookup-attributes.html)

## 本地验证

```bash
bash tests/nested_x11.sh .venv/bin/python -m pytest -q
.venv/bin/python tests/ocr_matrix.py
.venv/bin/python tests/ocr_matrix.py --external
.venv/bin/python tests/ocr_ui_samples.py
```

HTTP 与 HTTPS 自动化测试使用本机模拟服务。实际推理环境和数据见 [验收报告](v0.1.6a-validation.md#最终交互与-ocr-扩展验收)。
