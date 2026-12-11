# Notebook 分关学习验收夹具（实验二：数据降维与 KMeans 聚类）

本目录是 `docs/notebook-staged-learning-spec.md` §8 规定的验收输入材料**只读副本**，
供后端验收测试（`backend/tests/automated/test_notebook_staged_*.py`）与后续
Docker / 浏览器专项复用。

## 1. 来源

- 规格记录的交接源目录（原机器绝对路径）：
  `[private acceptance handoff]`
- 本机实际文件目录（本次复制来源）：
  `[private course materials handoff]`
- 复制日期：2026-11-02（接手基线 `master` @ `95aa3c5`）。
- 复制方式：逐字节 `cp -p` 复制，复制后与源文件 `cmp` 一致；源文件未做任何修改。

数据集署名：R. A. Fisher (1936), *Iris*, UCI Machine Learning Repository。
本夹具的 `iris.csv` 与 UCI 的 `bezdekIris.data` 150 行数据逐行一致，
夹具增加了列名，并将三种分类按原顺序编码为 `0`、`1` 和 `2`。
UCI 将该数据集标为 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。
[数据集来源与引用](https://doi.org/10.24432/C56C76)

课堂 Notebook 和参考解答的公开分发授权需另行向材料权利人确认。

## 2. 文件清单

| 文件 | 用途 | 原始大小 | SHA-256 |
|---|---|---|---|
| `实验二 数据降维与Kmeans聚类实践.ipynb` | 学生版 Notebook（24 个单元格，含填空占位符与 `答：` 作答格） | 708451 B | `840c96bab2ebe30264f04bc2c03a4f9420ae7b9303606fb8c635b40072473e29` |
| `实验二 数据降维与Kmeans聚类实践 - 代码参考.ipynb` | 参考解答版 Notebook（28 个单元格，含参考代码、分析回答与拓展任务实现） | 824835 B | `750a27f88032ce00084efb9dbc0156126a383d76c55eeb92ff1f33ee83b6eaa1` |
| `iris.csv` | 原始教学数据集（150 行 × 5 列，旧相对路径 `./iris.csv` 的读取对象） | 2767 B | `753b2c2aedcef161282d5175430b5841e91a01539622e799c562aa4d8febad02` |
| `manifest.json` | 夹具完整性清单与 §8.2 关卡映射建议（测试可读，不参与业务逻辑） | — | — |

文件权限保持只读（`-r--r--r--`），避免测试或实施过程误改验收材料。

## 3. 使用约定

- **不得修改原始材料**，也不得修改本目录内的副本内容。验收需要“教师确认的修改”
  （例如 §4.2 中 `答：` 代码格转可填写 Markdown、拓展部分人工配对）时，由实施方
  在测试运行时对**副本再复制**后操作，不改本目录文件。
- 测试通过 `pathlib.Path` 读取，中文文件名按原始文件名引用（不要重命名/转义）；
  典型写法：

  ```python
  from pathlib import Path

  FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "notebook_staged"
  STUDENT_NOTEBOOK = FIXTURES / "实验二 数据降维与Kmeans聚类实践.ipynb"
  REFERENCE_NOTEBOOK = FIXTURES / "实验二 数据降维与Kmeans聚类实践 - 代码参考.ipynb"
  IRIS_CSV = FIXTURES / "iris.csv"
  ```

- 需要上传/落盘的用例先复制到 `tmp_path` 再操作，保证夹具目录只读且用例可重复执行。
- `manifest.json` 只记录事实与建议（哈希、行列、单元格 ID、§8.2 关卡划分），
  断言仍必须走真实 API / 数据库，不能把清单当成业务判定结果。

## 4. 结构与验收要点（对应规格 §8.2）

学生版单元格顺序（`manifest.json` 中 `notebooks.student.code_cells` 为完整列表）：

| 规格关卡 | 属性 | 学生版单元格 ID | 程序检查重点（规格 §8.2） |
|---|---|---|---|
| 数据读取与探索 | 必做 | `46be8d2d`（库导入）、`d1776809`（读 `./iris.csv`）、`391df67e`（pairplot）、`c069e1fd`（`答：` 作答格） | 150 行、字段集合、数值特征与标签完整、图表输出 |
| PCA 降维 | 必做 | `eff895fe`、`578dbbaf` | `X` 为 150×4、标签列被排除、`X_pca` 为 150×2、解释方差有效 |
| 降维后聚类 | 必做 | `fc578f12`、`dddcad32` | 150 个预测标签、3 个簇、簇中心维度、ARI 由标签重新计算 |
| 原始特征聚类 | 必做 | `9bca6f23` | 使用原始特征、样本数正确、指标计算正确 |
| K 值选择 | 选做 | `1162be0e`（学生版为空占位） | K=2…10 结果数量、惯性/轮廓系数有效、曲线输出存在 |

结构差异（规格 §4.2，导入时进入人工配对）：

- 学生版 24 个单元格，参考版 28 个单元格：`答：` 作答格（`c069e1fd`）在参考版为
  已填写回答（238 字符），应提示转换为可填写 Markdown；拓展任务学生版仅一个空代码格
  `1162be0e`，参考版拆为 5 个单元格（肘部法则 + 轮廓系数）。
- 两版相同的单元格保留稳定的 8 位单元格 ID（`manifest.json` 记录共同 ID），
  可作为 §4.2「按稳定 `cell_id` 自动匹配」的验收样本。
- 学生版读取的是旧相对路径 `./iris.csv`（`d1776809`），对应 §4.5 中
  `./iris.csv` → `/course/iris.csv` 的修改建议验收样本。

`iris.csv`：150 个数据行，列 `sepal_length, sepal_width, petal_length, petal_width, species`，
`species` 取值 `0/1/2`（各 50 行）。预期值（行数、形状、ARI 等）必须由固定数据、
实际发布环境与教师确认的参考试跑生成，本目录不预置数值结论。
