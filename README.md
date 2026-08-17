# tweet_video_downloader

批量下载推特(X)视频的命令行工具。通过 yt-dlp 分别下载 HLS 分轨的视频流和音频流，再用 ffmpeg 合并，**不会出现"前几秒只有声音没有画面"的问题**。

## 依赖

```
yt-dlp          # 下载视频（支持 Twitter HLS 分轨）
gallery-dl      # 枚举用户媒体时间线 / 点赞列表
ffmpeg          # 合并分轨视频
prompt_toolkit  # 交互式选择界面
```

安装：

```bash
pip install --user yt-dlp gallery-dl prompt_toolkit
# ffmpeg 需通过系统包管理器安装
```

还需在 Firefox（或其他浏览器）中登录 X/Twitter，脚本通过 `--cookies-from-browser` 读取登录态。下载需要认证的推文（如 NSFW）时必须登录。

## 功能

- **批量下载指定推文**：传入多个推文链接或从文件读取
- **下载某账号所有视频**：枚举用户媒体时间线
- **下载点赞视频**：自己的或指定账号的（对方需公开点赞列表）
- **交互式选择**：获取列表后弹出复选框界面，支持筛选、全选、范围选择
- **自动命名**：推文前 N 个字 + tweet ID
- **断点续传**：自动跳过已下载的文件

## 用法

### 1. 下载指定推文

```bash
python3 tweet_video_downloader.py URL1 URL2 ...
python3 tweet_video_downloader.py -f urls.txt      # 从文件读取，每行一个链接
```

### 2. 下载某账号所有视频

```bash
python3 tweet_video_downloader.py -u aowushayu
```

### 3. 下载点赞的视频

```bash
python3 tweet_video_downloader.py --likes            # 自己的点赞
python3 tweet_video_downloader.py --likes SCREEN_NAME  # 指定账号（需公开）
```

### 4. 常用选项

| 选项 | 说明 |
|------|------|
| `-o DIR` | 输出目录，默认当前目录 |
| `-c BROWSER` | cookies 来源，默认 `firefox`（支持 chromium/chrome/edge） |
| `-n N` | 文件名取推文前 N 个字，默认 15 |
| `--no-skip` | 不跳过已下载的文件 |
| `--no-select` | 跳过交互式选择，直接下载全部 |
| `--limit N` | 用户/点赞模式最多枚举 N 个视频 |

### 5. 交互式选择

默认开启。获取列表后弹出复选框界面，列表按**从新到旧**排列，全部预选：

| 按键 | 功能 |
|------|------|
| `↑↓` / `jk` | 移动光标 |
| `Space` | 切换选中 |
| `a` / `n` | 全选 / 全不选（当前筛选结果） |
| `r` | 从第一个选到光标处，其余取消 |
| `/` | 进入筛选模式（输入关键词过滤） |
| `PgUp/PgDn` | 翻页 |
| `g` / `G` | 跳到最顶 / 最底 |
| `Enter` | 确认选择 |
| `Esc` / `q` | 取消 |

加 `--no-select` 可跳过此步骤直接下载全部。

## 示例

```bash
# 下载两个推文
python3 tweet_video_downloader.py \
  https://x.com/aowushayu/status/1819955169746210939 \
  https://x.com/randaedonanika/status/2088946956437725250

# 下载 aowushayu 的所有视频到 ~/videos 目录
python3 tweet_video_downloader.py -u aowushayu -o ~/videos

# 下载自己点赞的前 20 个视频，跳过交互直接下载
python3 tweet_video_downloader.py --likes --limit 20 --no-select
```
