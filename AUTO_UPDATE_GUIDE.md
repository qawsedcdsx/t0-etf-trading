# 股票数据自动更新设置指南

## 1. 项目结构

```
├── stock_updater.py      # 股票数据更新脚本
├── stock_tracker.xlsx    # 股票数据表格（自动生成）
├── .env                  # 配置文件（Tushare token，可选）
├── auto_update_stocks.sh # 自动更新脚本
└── AUTO_UPDATE_GUIDE.md  # 本指南文档
```

## 2. 功能说明

- **stock_updater.py**: Python脚本，用于获取股票实时数据并更新到Excel表格
- **stock_tracker.xlsx**: 生成的Excel表格，包含自选股的代码、名称、价格、涨跌幅等信息
- **.env**: 存放 Tushare token（可选，不填也能正常使用）
- **auto_update_stocks.sh**: 自动更新脚本，用于快速执行数据更新

### 数据源说明

脚本按以下优先级自动切换数据源，无需手动干预：

| 优先级 | 数据源 | 是否需 token | 说明 |
| --- | --- | --- | --- |
| 1 | 腾讯实时行情 | 否 | 盘中实时价格，免费，推荐 |
| 2 | 新浪实时行情 | 否 | 腾讯接口异常时自动切换 |
| 3 | Tushare 日线 | 是 | 前两个都失败时的兜底，收盘价 |

**默认开箱即用，不需要任何 token 就能拿到盘中实时价格。**

## 3. 初始设置

### 3.1 安装依赖

```bash
# 安装必要的Python包
pip install pandas openpyxl requests
```

### 3.2 配置自选股

编辑 `stock_updater.py` 文件，修改 `STOCKS` 列表增删品种。当前预置了 30 只 T+0 ETF：

```python
STOCKS = [
    {"code": "513050", "name": "中概互联网ETF", "category": "跨境"},
    {"code": "518880", "name": "黄金ETF", "category": "商品"},
    {"code": "511010", "name": "国债ETF", "category": "债券"},
    {"code": "511880", "name": "银华日利", "category": "货币"},
    # 按同样格式继续添加...
]
```

`category` 决定页面上标签的颜色，可填 `跨境`、`商品`、`债券`、`货币`，也可自定义其他值。

代码前缀由程序自动识别，无需手写 `sh`/`sz`：

| 开头 | 市场 | 说明 |
| --- | --- | --- |
| 6 / 9 | 沪市 | 股票、B股 |
| 5 | 沪市 | ETF、LOF（513050、518880、511010 等） |
| 0 / 2 / 3 | 深市 | 股票、创业板 |
| 1 | 深市 | ETF、LOF（159920、161129 等） |
| 4 / 8 | 北交所 | 股票 |

> 改完 `STOCKS` 后需要重启后端服务才能生效。

### 3.3 配置 Tushare Token（可选）

腾讯、新浪实时接口已经能满足盘中实时价格需求，**通常不需要配置 Tushare**。只有当您需要使用 Tushare 作为兜底数据源时，才需要：

1. 访问 https://tushare.pro/register 注册账号（注册免费，赠送 120 积分）
2. 登录后进入「个人主页」复制 token
3. 打开项目根目录的 `.env` 文件，把 token 粘到等号后面（不要加引号或空格）：

```
TUSHARE_TOKEN=你的token粘贴在这里
```

4. 保存后重启后端服务即可生效

> 注意：Tushare 的**实时行情**接口需要 5000+ 积分，本项目使用的是免费的 `daily` 日线接口（120 积分），返回的是收盘价而非盘中价。所以想要盘中实时价格，请依赖腾讯/新浪数据源。

## 4. 手动更新数据

### 4.1 方法一：直接运行Python脚本

```bash
python stock_updater.py
```

### 4.2 方法二：运行自动更新脚本

```bash
./auto_update_stocks.sh
```

## 5. 自动更新设置

### 5.1 macOS系统

1. 打开「自动操作」应用
2. 创建新的「快速操作」
3. 选择「运行Shell脚本」
4. 输入脚本内容：

```bash
cd /Users/mima4ge1/Documents/trae_projects/python
python stock_updater.py
```

5. 保存为「更新股票数据」
6. 打开「系统偏好设置」→「用户与群组」→「登录项」
7. 添加刚才创建的快速操作

### 5.2 Windows系统

1. 创建一个批处理文件 `update_stocks.bat`：

```batch
@echo off
cd /d "%~dp0"
python stock_updater.py
echo 股票数据更新完成！
pause
```

2. 将批处理文件添加到启动文件夹

### 5.3 定时执行（推荐）

#### macOS/Linux系统

使用launchd（macOS）或systemd（Linux）设置定时任务：

**macOS示例**：

1. 创建 `com.stock.updater.plist` 文件：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.stock.updater</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>/Users/mima4ge1/Documents/trae_projects/python/stock_updater.py</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>9</integer>
        <key>Minute</key>
        <integer>30</integer>
        <key>Weekday</key>
        <integer>1</integer> <!-- 1-5 表示周一到周五 -->
    </dict>
    <key>StandardOutPath</key>
    <string>/Users/mima4ge1/Documents/trae_projects/python/update.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/mima4ge1/Documents/trae_projects/python/update_error.log</string>
</dict>
</plist>
```

2. 将文件复制到 `~/Library/LaunchAgents/` 目录
3. 加载启动项：

```bash
launchctl load ~/Library/LaunchAgents/com.stock.updater.plist
```

## 6. 使用WPS查看和编辑

1. 打开WPS Office
2. 点击「打开」按钮，选择 `stock_tracker.xlsx` 文件
3. 查看股票数据，WPS会自动格式化表格
4. 可以根据需要对表格进行美化，如添加条件格式、图表等

## 7. 故障排除

### 7.1 脚本运行失败

- 检查Python是否安装：`python --version`
- 检查依赖是否安装：`pip list | grep pandas`
- 查看错误信息：脚本运行时会输出错误信息

### 7.2 数据更新失败

- 检查网络连接
- 检查Tushare API密钥是否正确（如果使用真实数据）
- 查看 `update_error.log` 文件了解详细错误

### 7.3 Excel文件打开失败

- 确保脚本已成功运行并生成了 `stock_tracker.xlsx` 文件
- 检查文件权限：`ls -la stock_tracker.xlsx`
- 尝试重启WPS后再次打开

## 8. 自定义设置

### 8.1 修改更新频率

- 在启动项配置中修改执行时间
- 或手动运行脚本进行即时更新

### 8.2 添加更多股票

编辑 `stock_updater.py` 文件中的 `STOCKS` 列表：

```python
STOCKS = [
    {"code": "600519", "name": "贵州茅台"},
    {"code": "000858", "name": "五粮液"},
    # 添加更多股票...
]
```

### 8.3 调整数据字段

如果需要添加更多数据字段，可以修改脚本中的数据获取和保存逻辑。

## 9. 注意事项

- **数据来源**：默认使用模拟数据，如需真实数据请配置Tushare API
- **更新时间**：建议在股市交易时间内更新数据（9:30-11:30, 13:00-15:00）
- **文件权限**：确保脚本有执行权限，Excel文件有读写权限
- **网络连接**：获取真实数据时需要稳定的网络连接

## 10. 联系方式

如有问题，请参考Tushare文档或咨询相关技术人员。

---

**版本**：v1.0
**更新日期**：2026-02-13
