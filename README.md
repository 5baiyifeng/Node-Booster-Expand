# Node-Booster-Expand

**Node-Booster-Expand** 是 [Node-Booster](https://blenderartists.org/t/node-booster-extending-blender-node-editors) 的配套 Blender 几何节点扩展（v2.0.0）。它提供三大核心能力：

- **LaTeX to Expression & Parameter**：将 LaTeX 数学公式转换为 Node-Booster **Math Expression** / **Vector Expression** 表达式，并通过单条 `parameter`（Bundle）总线批量打包与串联动态/静态参数。
- **微分几何与流形可视化套件（Differential Geometry）**：内置矢量场与李拖曳流搬运、二维参数曲面诱导度规测地线与平行移动（支持 Python AST 自动符号求导与极点自适应微步加密）、内置/自定义曲线坐标系（含牛顿等值面投影闭合校正）、跨节点组零开销全局变量（`DG Global Set / Get`）及第一/第三视角测地线跟拍相机系统。
- **内禀度规、手推克氏符与 2D/3D/4D 广义相对论时空系统**：摆脱 $\mathbb{R}^3$ 欧氏嵌入限制，支持直接定义 2D/3D/4D 时空内禀度规 $g_{\mu\nu}$（内置球面 $S^2$、庞加莱双曲圆盘/半平面 $\mathbb{H}^2$、闵可夫斯基、史瓦西与爱丁顿-芬克尔斯坦黑洞预设）或稀疏手推克氏符 $\Gamma^\lambda_{\mu\nu}$（支持无挠/有挠联络），自动编译解析克氏符并求解类时/类光时空测地线、内禀平行移动、Tissot 度规椭圆场与黑洞视界局部倾倒光锥场。

> 本插件必须依赖 Node-Booster 2.0+。单独安装本插件时不会启用，并会明确提示先安装并启用 Node-Booster。

---

## 1. 功能

- 新增几何节点 **LaTeX to Expression** 与 **Parameter**，都在 `Add → NodeBooster → Expressions` 下并列。
- LaTeX to Expression 提供两个标签页：
  - **Math Expression**：输入一条标量公式。
  - **Vector Expression**：输入 `x=`、`y=`、`z=` 三条公式。
- 输出 `expression` 字符串端口，可直接连接到 Math Expression / Vector Expression 的 `latex` 输入。
- 连接后自动：
  - 把转换后的表达式写入目标节点的表达式栏；
  - 把识别到的参数写入目标的 Float 参数列表，自动建立 `A`、`k`、`t`、`x` 等输入端口；
  - 保留 `latex` 连线。
- Parameter 每行都有一个原生 Float 输入接口，并将所有参数打包为**唯一一条 `parameter`（Bundle）输出**。连接到目标的 `parameter` 输入后，目标节点内部自动解包并按 name 匹配驱动同名参数（完美支持 `Separate XYZ`、`Position` 等场/Field 数据），画布上不再产生多条杂乱连线；未匹配的参数保持手动值。
- 两个节点都遵循同一套 UI 逻辑：深色节点体、蓝色选中标签、红色错误提示、表格/预览区。
- 节点内显示格式化后的公式预览、实际输出表达式、参数/常量/函数统计。
- 所有扩展都是**运行时**完成的：不修改 Node-Booster 的任何文件。禁用/卸载本插件后，`latex`、`parameter` 端口和补丁会被撤掉，Node-Booster 恢复原状。

## 2. 安装

### 2.1 前置条件

1. Blender **4.2+**（开发/验证环境为 Blender 5.3）。
2. 已安装并启用 **Node-Booster 2.0+**。
   - 在 `Blender 首选项 → 扩展 / 插件` 中确认 Node-Booster 已勾选。

### 2.2 安装本插件

**方式 A：扩展 zip（推荐）**

`dist/Node-Booster-Expand-2.0.0.zip` 可直接用于：

`Blender 首选项 → 扩展 → 从磁盘安装`（或“插件 → 从磁盘安装”）。

**方式 B：源码目录**

把整个 `Node-Booster-Expand` 目录放到 Blender 的扩展/插件目录，或在开发时用 `--python` 导入后调用 `register()`。

安装完成后启用 **Node-Booster-Expand**。如果提示未检测到 Node-Booster，请先启用 Node-Booster，再启用本插件。

## 3. 使用

1. 打开几何节点编辑器，新建/进入一个 Geometry Node Tree。
2. `Add → NodeBooster → Expressions → LaTeX to Expression`。
3. 选择标签页并输入公式，例如：

```latex
A\sin(kt-\frac{2\pi x}{\lambda})
```

4. 添加 **Math Expression** 节点。它会自动出现 `latex` 和 `parameter` 两个字符串输入。
5. 把 LaTeX to Expression 的 `expression` 输出连接到 Math Expression 的 `latex` 输入。
6. Math Expression 会自动填入：

```text
A*sin(k*t-2*π*x/lam)
```

并创建 `A`、`k`、`t`、`x`、`lam` 五个 Float 输入端口。`lam` 就是 `\lambda`。

Vector Expression 用法相同：在 LaTeX 节点切换到 **Vector Expression** 标签页，填 `x=`、`y=`、`z=`，再连接到 Vector Expression 的 `latex` 输入。输出形式为：

```text
[exprX,exprY,exprZ]
```

### 3.1 Parameter 节点

1. `Add → NodeBooster → Expressions → Parameter`。
2. 节点只有一个 `parameter` 输出；初始有 2 行；用 `+` 增加一行，用 `-` 删除最后一行。
3. 节点上方提供 `+` / `-` 按钮与可编辑的 `name` 列表（对应行接入接口后自动置灰为不可编辑），下方是对应的原生 **`[Float 接口 | name | value]`** 行（支持 `Separate XYZ`、`Position` 等场/Field 与静态数值直接连接）。
4. 未接入接口时，`name` 和 `value` 均可直接编辑；接入接口后：
   - `name` 保持原本填写的名称不变，变为不可编辑；
   - 若上游是静态数值源（如 `Value`、`Integer`、`Boolean` 节点，支持经过 Reroute），自动读取其数值到表格中；断开该行接口后，保留断开前读取到的 `name` 和 `value` 并恢复为可编辑状态；
   - 若上游是动态节点/场（如 `Separate XYZ`、`Math`、`Scene Time` 等），直接通过原生 Bundle 实时驱动目标节点。

例如：

| name | value |
| --- | --- |
| `t` | 1 |
| `x` | 2 |
| `y` | 3 |

5. 把 `parameter` 输出连接到 **Math Expression** 或 **Vector Expression** 新增的 `parameter` 输入。
6. 目标节点中与 name 同名的参数会自动处理：
   - 该行输入接口**未连接**：使用行内 `value` 字段的数值；
   - 该行输入接口**已连接**：目标同名参数直接由该输入源实时驱动，`name` 和 `value` 均变为不可编辑（静态源会自动读取数值到 `value` 栏）；
   - 目标参数为 `x`、`y`、`z` 时，`x` 自动变为 2，`y` 自动变为 3；
   - `z` 没有匹配项，保持你手动填入的值；
   - `t` 没有对应目标参数，被忽略，不会影响目标节点。
7. 修改 name/value、连接/断开某行输入、切换目标表达式或重新连接后，匹配关系会重新应用；未匹配的目标参数仍保持手动值。

补充说明：

- 行内 `value` 与 Float 接口都是 Float，适用于 Math Expression / Vector Expression 的标量参数端口。
- 如果出现重复 name，后面的行覆盖前面的行。
- 删除某一行后，目标节点不会自动恢复到该参数此前的旧值，只会停止继续覆盖。
- 断开某行的输入后，保留断开前读取到的 `name` 和 `value` 并恢复为可编辑状态，目标同名参数回退到该行 `value` 的数值。
- Parameter 支持链式串联：左侧顶部提供独立的 `parameter`（Bundle）输入接口，可直接接收上游 `Parameter` 节点的输出并通过原生 `NodeJoinBundle` 合并；节点顶部提供「本地优先 / 上游优先」切换按钮，控制同名参数冲突时的覆盖规则。
- Parameter 基于 Blender 5.3 原生 `NodeSocketBundle`（`NodeCombineBundle` / `NodeJoinBundle` / `NodeSeparateBundle`）：多条 Float/场输入就近接入 Parameter 后，只需连**唯一一条 `parameter` 线**到目标 Expression 节点，目标节点内部会自动解包并接入对应变量；断开 `parameter` 连线或禁用/卸载插件时，目标节点内部会自动恢复原有 `Group Input` 连线。

### 3.2 微分几何与广义相对论时空节点（`Add → Differential Geometry`）

所有微分几何节点位于几何节点编辑器顶层菜单 `Add → Differential Geometry`（简体中文界面下自动显示为 `微分几何`）：

1. **矢量场与流搬运（Vector Field & Flow）**
   - `DG Formula Vector Field`：支持普通表达式与 LaTeX（内置 `x, y, z, r, rho, theta, phi` 及自由参数 / `parameter` Bundle），自动执行 AST 符号求导输出精确雅可比列向量。
   - `DG Arrow Prototype` / `DG Orthogonal Triad` / `DG Colored Cube`：尾部严格对齐原点的无缝箭头、正交三轴标架与六面异色立方体原型。
   - `DG Vector Field` / `DG Integral Curve` / `DG Vector Flow Transport`：三维/二维矢量场采样、双向 `Start Time .. End Time` RK4 积分曲线，以及单矢量推前（`Single Vector`）、切空间线性推前（`Linear Frame`）与非线性流拖曳（`Nonlinear Flow`）三种李拖曳变形可视化。
2. **二维流形与测地线（2D Manifold & Geodesics）**
   - `DG Formula 2D Surface` / `DG 2D Manifold Surface`：编译参数曲面 $\mathbf{r}(u,v)$ Closure 并自动符号求导输出精确一阶/二阶偏导 `ru, rv, ruu, ruv, rvv`。
   - `DG 2D Geodesic` / `DG Geodesic Parallel Transport`：自动利用精确解析偏导（或外部黑盒 Closure 下的四阶色散匹配有限差分，`Epsilon = 0.015`）与极点自适应微步加密（`Adaptive Substepping`）求解曲面测地线及切矢量平行移动。
3. **内禀度规与相对论时空（Intrinsic Metric & Spacetime）**
   - `DG Intrinsic Metric`：支持 `2D / 3D / 4D Spacetime`、`Diagonal / Symmetric Full` 录入及一键预设（`2D Sphere S²`、`2D Poincaré Disk H²`、`2D Poincaré Half-Plane H²`、`4D Minkowski`、`4D Schwarzschild`、`4D Eddington-Finkelstein`），Python AST 自动执行分块符号矩阵求逆与符号偏导生成标准 `Connection`（`Closure`）。
   - `DG Custom Christoffel`：通过 `+ / -` 稀疏录入非零克氏符 $\Gamma^\lambda_{\mu\nu}$（未填项默认为 `0`），支持 `Torsion-Free Symmetric` 无挠/有挠切换。
   - `DG Intrinsic Geodesic` / `DG Intrinsic Parallel Transport`：支持 4D `Causal Type`（`Manual` / `Timelike ds² < 0` / `Null ds² = 0` 自动补全未来指向 $\dot{x}^0$）、5 种视口投影映射（笛卡尔坐标图、球对称三维空间、4D 时空图、自定义 Closure 投影）、真实雅可比尺缩 vs 归一化箭头尺度，以及 `Metric Norm` 守恒量实时检验输出。
   - `DG Metric Indicatrix / Light Cones`：在网格采样点上绘制二维黎曼 Tissot 度规单位圆椭圆场（$g_{ij}dx^i dx^j = \varepsilon^2$）或四维 2+1 局部光锥场（$g_{\mu\nu}dx^\mu dx^\nu = 0$）。
4. **坐标系、全局变量与跟拍相机（Coordinate Systems, Globals & Camera Rig）**
   - `DG Coordinate System & Lines`：支持笛卡尔、极坐标、柱坐标、球坐标及自定义参数/隐式曲线坐标系（内置牛顿等值面正交回拉校正器，闭合坐标线零漂移）。
   - `DG Global Set` / `DG Global Get`：基于隐藏共享 Provider 节点树实现跨 Node Group 全局变量与 Closure 场同步（支持 `All / Selected Node Groups` 作用域隔离，动画播放零 Python 开销）。
   - 侧边栏 `DiffGeo` 面板：提供第一/第三视角相机自动接管、一键纯黑世界环境与渲染输出防覆盖自动递增保护。

## 4. 支持的 LaTeX

| LaTeX | 转换结果 / 说明 |
| --- | --- |
| `\frac{a}{b}` / `\frac12` | `(a)/(b)` / `1/2` |
| `\sqrt{x}` / `\sqrt[n]{x}` | `sqrt(x)` / `x**(1/(n))` |
| `a^{b}` / `a_b` | `a**b` / 合并为变量名，如 `x_{max}` → `xmax` |
| `\sin \cos \tan \cot \sec \csc` | `sin cos tan 1/tan 1/cos 1/sin` |
| `\arcsin \arccos \arctan` | `asin acos atan` |
| `\sinh \cosh \tanh` | 同名函数 |
| `\ln x` / `\log x` / `\log_{10} x` | `log(x)` / `log(x)` / `log(x,10)` |
| `\exp x` | `exp(x)` |
| `\min(a,b)` / `\max(a,b)` | 同名函数 |
| `\operatorname{clamp}(x,0,1)` | `clamp(x,0,1)` |
| `\left( ... \right)` | 普通括号（尺寸命令被忽略） |
| `\cdot \times \div` | `* * /` |
| `\%` | `%`（取模；裸 `%` 仍视为 LaTeX 注释） |
| `\pi` | `π`（Node-Booster 会替换为 3.1415927） |
| `\alpha ... \omega`、`\Gamma ... \Omega` | 转为拉丁变量名，如 `\lambda` → `lam`，`\theta` → `theta` |
| `\hat{x}`、`\bar{x}`、`\vec{x}` 等 | 忽略装饰，按 `x` 处理 |
| `|x|` / `\abs{x}` | `abs(x)` |
| `[x,y,z]` | 向量字面量（Vector Expression 使用） |

### 4.1 变量命名

Node-Booster 使用 Python AST 解析表达式，因此变量名必须是合法标识符：

- `\lambda` 不能直接作为变量名（Python 关键字），所以映射为 **`lam`**；节点界面显示 `λ (lam)`。
- 其他 Python 关键字会自动加 `v` 后缀。
- 连续裸字母遵循 LaTeX 语义，按单变量相乘处理：`kt` = `k*t`，`abc` = `a*b*c`。
- 需要多字母变量时使用 `\mathrm{velocity}`、`\text{velocity}` 或 `\mathit{speed}`。

### 4.2 参数自动补全

LaTeX to Expression 会把识别到的参数同时写入目标节点的 `user_variables_float`。这样即使目标的 “ab”（Algebric Notation）开关打开，`lam`、`theta` 这类多字母参数也不会被拆分。连接后目标节点的 Float 参数列表会被本次 LaTeX 参数替换（Vector 参数列表不动）。

## 5. 不支持的写法

以下内容会得到明确的错误信息，而不是生成错误节点：

- 积分、求和、连乘、极限：`\int`、`\sum`、`\prod`、`\lim`；
- 矩阵、分段函数、`\binom`；
- `\pm`、`\mp`（请拆成两个公式）；
- 比较/等号（Math Expression 只接受算术表达式）；
- 真正的 LaTeX 排版引擎（本插件用 Unicode 文本预览，不依赖 KaTeX/MathJax）。

## 6. 非破坏性设计

- **不修改 Node-Booster 文件。** 启用本插件时，通过 Python 运行时给 Geometry Nodes 版的 Math Expression / Vector Expression 动态添加 `latex` 和 `parameter` 输入，并在目标节点重建表达式时保留它们。
- **禁用/卸载即恢复。** `unregister()` 会：
  1. 恢复两个参考节点被替换的方法；
  2. 删除所有 `latex`、`parameter` 端口，以及 Parameter 行输入到目标参数的直接连线；
  3. 移除菜单项和事件处理器。
- 参考插件可以单独安装、单独启用、单独卸载；本插件可以单独卸载而不影响它。
- 单独安装本插件时，`register()` 会检测不到参考节点并抛出带说明的 `RuntimeError`，Blender 会拒绝启用。

## 7. 目录结构

```text
Node-Booster-Expand/
├── __init__.py               # 注册/卸载、依赖检查
├── blender_manifest.toml     # Blender 扩展清单 (v2.0.0)
├── latex_parser.py           # 纯 Python LaTeX 解析器（无 bpy 依赖）
├── node.py                   # LaTeX to Expression / Parameter 节点与 UI
├── bridge.py                 # 对参考节点的运行时补丁、同步、旧工程自动升级
├── dg_common.py              # 几何节点构建器、AST 符号自动求导与共享 RK4/克氏符内核
├── dg_vector_field.py        # 模块 1：公式矢量场、积分曲线与流搬运（李拖曳）
├── dg_geodesic.py            # 模块 2：二维参数曲面、极点自适应测地线与平行移动
├── dg_coordinates.py         # 模块 3：内置/自定义参数与隐式坐标系（含牛顿等值面校正）
├── dg_intrinsic.py           # 模块 4：2D/3D/4D 内禀度规、手推克氏符、相对论测地线与光锥场
├── dg_globals.py             # 跨 Node Group 全局变量与共享 Closure 场 (Global Set / Get)
├── dg_camera.py              # 第一/第三视角相机绑定、纯黑世界环境与渲染防覆盖保护
├── dg_menus.py               # 几何节点顶层 Add -> Differential Geometry 菜单
├── i18n.py                   # 简体中文 (zh_HANS) 显示层翻译字典
├── README.md
├── LICENSE
├── dist/
│   └── Node-Booster-Expand-2.0.0.zip
├── tests/
│   ├── test_parser.py
│   ├── blender_smoke.py
│   └── test_dg_acceptance.py
└── tools/
    └── build_zip.py
```

## 8. 开发与验证

纯解析器测试：

```powershell
python tests\test_parser.py
```

Blender 集成 smoke test 与微分几何全量数值验收测试（需要先启用 Node-Booster）：

```powershell
blender.exe -b --python tests\blender_smoke.py
blender.exe -b --python tests\test_dg_acceptance.py
```

构建扩展 zip：

```powershell
python tools\build_zip.py
```

或使用 Blender 官方构建：

```powershell
blender.exe --command extension build --source-dir . --output-filepath dist\Node-Booster-Expand-2.0.0.zip --valid-tags=""
```

## 9. 许可

GPL-2.0-or-later。与 Node-Booster 的许可保持一致。
