# bio_spider

`bio_spider` 是一个药物/抗体知识抓取与清洗项目。它可以从药物名列表或范围配置出发，抓取 Wikipedia、UniProt 和 seed URL 页面，抽取医疗用途、作用机制、靶点蛋白、结构/功能字段，并对收集到的文本做相似度检测。

项目当前主要面向治疗性抗体、药物靶点、医疗用途和作用机制等生物医药信息。

## 主要特性

- **药物名定向抓取**：输入药物/抗体名称，输出 Wiki 医疗用途、作用机制和 UniProt 靶点蛋白字段。
- **OAS 主表入口**：支持把处理后的 OAS paired 抗体表作为主数据源，做字段审计、key 识别、自然语言语料导出和分类标签导出。
- **OAS 到治疗抗体映射探针**：用 OAS heavy/light 序列和 Thera-SAbDab 治疗抗体序列做高置信匹配，生成可接 Wiki/UniProt 的映射表。
- **范围式爬虫**：通过 `scope` JSON 定义大范围，自动从 API、分类页、搜索和 seed URL 发现候选。
- **URL 跳转抓取**：从配置的 URL 出发，在允许域名和路径规则内继续跳转。
- **语义过滤**：抓到页面后先做相关性判断，避免泛页面进入后续语料。
- **可选小模型复核**：默认不调用模型；需要时可以开启低成本模型做边界样本的相关性判断。
- **文本相似度检测**：将 Wiki、UniProt、网页正文统一成文本块，用 TF-IDF + cosine similarity 找相似内容。
- **可复跑缓存**：HTTP 和可选 LLM 结果会缓存在输出目录，重复运行不会无谓请求。
- **审计友好**：不相关页面也会保留在 `web_documents.jsonl`，方便回看为什么被过滤。

## 安装与环境

项目只依赖 Python 标准库，当前不需要额外安装第三方包。

```bash
python3 --version
python3 -m bio_spider --help
```

如果要开启 OpenAI 小模型相关性复核，需要额外设置 API key：

```bash
export OPENAI_API_KEY="你的 key"
```

默认配置不会调用模型，不会产生模型费用。

## 模式零：OAS paired 数据处理

如果主数据是 OAS paired 子集，应先从 OAS 表开始，而不是先爬 Wiki。OAS 记录是抗体序列记录，核心 key 通常是：

- `antibody_id`：OAS 内部记录 ID。
- `antibody_sequence_hash`：序列去重/序列级 join key。
- `antibody_heavy_sequence` / `antibody_light_sequence`：重链/轻链序列。
- `cdr*_heavy` / `cdr*_light`：CDR 区域。
- `v_call_*` / `d_call_*` / `j_call_*`：V/D/J 基因注释。
- `species`、`disease`、`b_source`、`b_type`、`isotype_*`：分类和条件标签。

输入支持处理后的 `.csv`、`.tsv`、`.jsonl`、`.parquet`，也支持 OAS 官方数据单元常见的 `.csv.gz` / `.tsv.gz`。官方 raw 文件第一行 metadata JSON 会被自动读取，并补到每条记录的 `species`、`disease`、`b_source`、`b_type`、`study_author` 等字段里。

### 1. 审计 OAS 表

```bash
python3 -m bio_spider oas-inspect \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --schema bio_spider/oas/oas_processed_schema_20260610.csv \
  --out outputs/oas_sample_profile
```

大表可以加 `--max-rows` 先抽样审计：

```bash
python3 -m bio_spider oas-inspect \
  --input data/interim/antibody_master_oas_paired_new_human.parquet \
  --schema bio_spider/oas/oas_processed_schema_20260610.csv \
  --out outputs/oas_profile_100k \
  --max-rows 100000
```

输出：

- `oas_profile.json`：总览、完整性、序列长度统计、top category。
- `oas_columns.csv`：每列非空率、观测唯一值数、top values。
- `oas_key_candidates.csv`：哪些字段适合作为内部 ID、序列 key、分类标签或外部查询 key。
- `oas_sample_records.jsonl`：原始样例记录。

### 2. 导出 OAS 自然语言语料和标签

```bash
python3 -m bio_spider oas-export-docs \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --out outputs/oas_sample_docs \
  --max-records 1000
```

输出：

- `oas_records_normalized.csv`：筛选后的标准字段表。
- `oas_text_corpus.jsonl`：每条 paired 抗体记录的英文/中文自然语言描述、序列、CDR 和标签。
- `oas_text_preview.csv`：给人工快速查看的文本预览表，直接包含 `text_en`、`text_zh` 和关键标签。
- `oas_translation_pairs.jsonl`：英文到中文翻译训练样例。
- `oas_classification_labels.csv`：鉴别/分类任务标签，比如 `species`、`disease`、`isotype`、`heavy_v_family`、`productive_pair`。
- `oas_export_manifest.json`：导出统计和输出文件清单。

注意：当前 OAS 示例表没有 `antibody_name` 或 `therapeutic_name` 字段，所以不能直接拿 OAS 行去查 Wiki/UniProt。Wiki/UniProt enrichment 只有在你额外提供可信的 `antibody_id/name -> therapeutic antibody/target` 映射表时才适合接上。

### 3. 一条命令跑 OAS -> UniProt -> 文本知识链

如果目标是“知识”，优先用这条链路。它会从 OAS 的 `v_call_heavy`、`d_call_heavy`、`j_call_heavy`、`v_call_light`、`d_call_light`、`j_call_light` 抽取候选，例如把 `IGHV1-2*02` 规整成 `IGHV1-2`，先查 UniProt accession、protein name、function、features、PDB/AlphaFold，再用 NCBI Gene 补基因描述、summary、染色体位置，最后可选补 Wiki 背景摘要。默认只输出结构化字段和原始摘要，不生成 `knowledge_text_en` / `knowledge_text_zh`。

```bash
python3 -m bio_spider oas-knowledge \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --out outputs/oas_knowledge_sample \
  --max-records 1000
```

如果 OAS 是 mouse 或者很多条目没有 reviewed Swiss-Prot 记录，可以放宽到 TrEMBL：

```bash
python3 -m bio_spider oas-knowledge \
  --input outputs/oas_official_examples/SRR11528761_paired_first5.csv.gz \
  --out outputs/oas_knowledge_official5 \
  --max-records 5 \
  --reviewed any \
  --workers 4
```

输出：

- `oas_knowledge.csv`：最终知识表，包含 UniProt 字段、可选 Wiki 摘要、`knowledge_text_en` 和 `knowledge_text_zh`。
- `oas_knowledge.jsonl`：详细记录，保留候选、UniProt 查询结果、NCBI Gene 查询结果和 Wiki 查询结果。
- `oas_knowledge_missing.csv`：UniProt 和 NCBI Gene 都找不到，或都无法唯一选择的候选。
- `oas_knowledge_manifest.json`：扫描数、候选数、成功数和参数。

质量策略：

- OAS paired 数据本身通常没有治疗性抗体药名或可靠靶点，默认查的是抗体自身 V/D/J 基因片段知识，不是药物靶点。
- Wiki 只做补充背景，不作为标准化主来源。
- `wiki_extract` 保留 Wiki API 返回的原始摘要；如果只命中 `IGH@`、`IGK@`、`IGL@` 这类泛化 locus 页面，会标记为 `wiki_match_type=locus`。
- NCBI Gene 是基因级兜底来源。对 UniProt 找不到或 UniProt 多结果不唯一的 V/D/J 基因，仍可输出 Gene ID、description、summary 和染色体位置。
- 如果只想复现早期的 UniProt + Wiki 行为，可以加 `--no-ncbi-gene`。
- 默认不生成 `knowledge_text_en` / `knowledge_text_zh`，避免把拼接文本当成原始数据。确实需要训练用拼接文本时，加 `--include-generated-text`。
- `--workers` 控制每个候选的并发查询线程数，默认 4。输出仍按候选排序写入，HTTP cache 写入带锁，重复跑同一批不会重复请求。

注意：这一步查的是 OAS 抗体自身的 V/D/J 基因片段知识，不是治疗抗体靶点。治疗抗体靶点仍然需要额外的 antibody/target 映射。

### 4. 只查 UniProt 结构化知识

如果只要结构化字段，不要最终文本或 Wiki 背景，可以单独跑 UniProt。

```bash
python3 -m bio_spider oas-protein-uniprot \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --out outputs/oas_protein_uniprot_sample \
  --max-records 1000
```

如果 OAS 是 mouse 或者很多条目没有 reviewed Swiss-Prot 记录，可以放宽到 TrEMBL：

```bash
python3 -m bio_spider oas-protein-uniprot \
  --input outputs/oas_official_examples/SRR11528761_paired_first5.csv.gz \
  --out outputs/oas_protein_uniprot_official5 \
  --max-records 5 \
  --reviewed any
```

输出：

- `oas_protein_candidates.csv`：从 OAS 字段抽出的候选基因/蛋白、来源字段、原始值和示例 OAS ID。
- `oas_protein_uniprot.csv`：UniProt 查询成功的结构化知识，包含 accession、protein name、function、structure summary、PDB/AlphaFold。
- `oas_protein_uniprot.jsonl`：详细记录，保留 UniProt 原始解析和候选信息。
- `oas_protein_uniprot_missing.csv`：没有匹配或匹配不唯一的候选。

注意：这一步查的是 OAS 抗体自身的 V/D/J 基因片段知识，不是治疗抗体靶点。治疗抗体靶点仍然需要额外的 antibody/target 映射。

### 5. 只查 Wiki 背景摘要

如果还需要自然语言背景，可以在 UniProt 之后再用 Wiki 作为补充。它查的是 Wiki 页面摘要，不作为蛋白标准化主来源。

```bash
python3 -m bio_spider oas-protein-wiki \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --out outputs/oas_protein_wiki_sample \
  --max-records 1000
```

输出：

- `oas_protein_candidates.csv`：从 OAS 字段抽出的候选蛋白/基因、来源字段、原始值和示例 OAS ID。
- `oas_protein_wiki.csv`：Wiki 查询成功的结果，包含页面标题、链接和摘要。
- `oas_protein_wiki.jsonl`：详细记录，保留 Wiki 搜索候选和查询过程。
- `oas_protein_wiki_missing.csv`：没有可靠 Wiki 页面或被相关性过滤掉的候选。

注意：这一步查到的是 OAS 的免疫球蛋白 V/D/J 基因或 locus 背景，不是治疗抗体药物名，也不是抗体靶点蛋白。氨基酸序列本身不会直接拿去搜 Wiki 标题。

### 6. 用 Thera-SAbDab 序列库摸索 OAS 到治疗抗体映射

如果没有现成映射表，可以先用 OAS 的 heavy/light 序列去匹配 Thera-SAbDab 治疗性抗体参考序列。默认会在线下载并缓存 Thera-SAbDab CSV；也可以用 `--thera-csv` 指定本地文件。

```bash
python3 -m bio_spider oas-map-therapeutics \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --out outputs/oas_thera_probe \
  --max-records 1000
```

默认阈值非常保守：要求 heavy 和 light 两条链都完全匹配。这样不会把普通 OAS repertoire 序列随便贴成治疗性抗体。如果想做探索性近似匹配，可以降低阈值，但结果必须人工复核：

```bash
python3 -m bio_spider oas-map-therapeutics \
  --input data/interim/antibody_master_oas_paired_new_human.parquet \
  --out outputs/oas_thera_near \
  --min-identity 0.98 \
  --min-coverage 0.95 \
  --min-matched-chains 2
```

输出：

- `oas_therapeutic_mapping.csv`：高置信唯一匹配，字段包含 `antibody_id`、`antibody_name`、`target_symbol`、`target_alias`，可直接作为下一步 `oas-enrich --mapping` 输入。
- `oas_therapeutic_matches.csv`：候选匹配明细，包含 heavy/light identity、coverage、匹配类型和 Thera-SAbDab 临床/状态字段。
- `oas_therapeutic_unmatched.csv`：没有匹配或匹配不唯一的 OAS 记录。
- `oas_therapeutic_mapping_manifest.json`：参考库来源、阈值、扫描数、接受映射数和未匹配数。

注意：`oas-map-therapeutics` 做的是序列证据匹配，不是 OAS 官方药名 API。OAS 本身主要提供 repertoire 序列和元数据；治疗抗体名称、靶点和临床状态来自 Thera-SAbDab。

### 7. 用可信映射表把 OAS 接到 Wiki/UniProt

如果你有一张经过人工或序列比对确认的映射表，可以把 OAS 记录接到现有 Wiki/UniProt enrichment。

映射表示例：

```csv
antibody_id,antibody_name,target_symbol,target_alias
example_oas_record_id,Rituximab,MS4A1,CD20
```

模板文件在 [examples/oas_mapping_template.csv](examples/oas_mapping_template.csv)。

运行：

```bash
python3 -m bio_spider oas-enrich \
  --input bio_spider/oas/oas_master_current_sample2_20260610.csv \
  --mapping outputs/oas_thera_probe/oas_therapeutic_mapping.csv \
  --join-key antibody_id \
  --out outputs/oas_enriched
```

输出：

- `oas_enriched_results.csv`：OAS join 字段 + Wiki/UniProt enrichment 字段。
- `oas_enriched_results.jsonl`：详细 JSONL，包含 OAS 字段、mapping 字段和 enrichment 详情。
- `oas_enriched_missing.csv`：映射后仍需要人工处理的记录。
- `oas_enrich_manifest.json`：join 和 enrichment 统计。

注意：不要把任意 OAS 序列直接映射成某个治疗性抗体名。只有在 `antibody_id`、`antibody_sequence_hash`、抗体名称或序列相似性证据可信时，才应该做这一步。

## 模式一：药物名列表抓取

适合你已经有一批药物/抗体名称，只想补 Wiki 和 UniProt 字段。

```bash
python3 -m bio_spider run \
  --input drugs.txt \
  --out outputs/run_demo \
  --lang en,zh \
  --manual-targets manual_targets.csv
```

输入支持两种格式：

- `.txt`：一行一个药物名。
- `.csv`：必须包含 `name` 列。

示例 `drugs.txt`：

```text
Rituximab
Trastuzumab
Adalimumab
Pembrolizumab
```

`manual_targets.csv` 是可选文件，用来人工指定靶点，优先级最高：

```csv
drug_name,target_symbol,target_alias
trastuzumab,ERBB2,HER2
rituximab,MS4A1,CD20
```

输出文件：

- `results.csv`：方便人工查看的表格。
- `results.jsonl`：详细记录，保留章节文本、原始字段和多值结构。
- `missing_targets.csv`：自动解析失败或需要人工补靶点的条目。

## 模式二：范围式爬虫

适合你只定义一个大方向，让 spider 自己从几个 API、分类页和 URL 开始找数据。

```bash
python3 -m bio_spider crawl \
  --scope examples/antibody_scope.json \
  --out outputs/demo_semantic \
  --max-entities 3 \
  --similarity-threshold 0.35
```

常用参数：

- `--scope`：范围配置 JSON。
- `--out`：输出目录。
- `--manual-targets`：可选人工靶点表。
- `--max-entities`：临时限制实体数量，适合小规模试跑。
- `--similarity-threshold`：临时覆盖文本相似度阈值。
- `--min-interval`：未缓存 HTTP 请求之间的最小间隔，默认 `0.25` 秒。
- `--timeout`：HTTP 超时秒数，默认 `30` 秒。

范围式爬虫输出：

- `discovered_entities.csv`：从人工实体、文件、Wiki 搜索和 Wiki 分类合并出的候选实体。
- `web_documents.jsonl`：seed URL 抓到的网页、链接和语义过滤结果。
- `documents.jsonl`：进入相似度计算的标准化文本块。
- `similarity_pairs.csv`：相似度超过阈值的文本对。
- `results.csv`：药物级汇总结果。
- `results.jsonl`：药物级详细结果。
- `missing_targets.csv`：缺失靶点或需要人工处理的条目。
- `crawl_manifest.json`：本次运行的配置摘要、计数和输出清单。

## scope 配置说明

示例文件在 [examples/antibody_scope.json](examples/antibody_scope.json)。

核心字段：

```json
{
  "name": "antibody_medical_scope",
  "languages": ["en", "zh"],
  "max_entities": 25,
  "manual_entities": ["Rituximab", "Trastuzumab"],
  "wiki": {
    "searches": [
      {
        "language": "en",
        "query": "therapeutic monoclonal antibody CD20 HER2 PD-1 TNF",
        "max_results": 10
      }
    ],
    "categories": [
      {
        "language": "en",
        "title": "Category:Monoclonal antibodies for tumors",
        "max_pages": 10
      }
    ]
  },
  "seed_urls": [
    {
      "url": "https://en.wikipedia.org/wiki/Rituximab",
      "entity": "Rituximab",
      "allowed_domains": ["en.wikipedia.org"],
      "include_patterns": ["/wiki/"],
      "exclude_patterns": [":", "Main_Page"],
      "max_depth": 1,
      "max_pages": 5
    }
  ]
}
```

字段含义：

- `manual_entities`：手工给定的起始药物/抗体名。
- `entity_files`：可选，更多实体文件，支持 TXT 或带 `name` 列的 CSV。
- `wiki.searches`：用 Wikipedia API 搜索候选页面。
- `wiki.categories`：枚举 Wikipedia 分类页里的候选页面。
- `seed_urls`：从指定网页开始抓取并跳转。
- `similarity`：相似度阈值和数量限制。
- `relevance_filter`：网页语义过滤规则。

`seed_urls` 里的 URL 过滤是粗过滤：

- `allowed_domains` 匹配 URL host。
- `include_patterns` 和 `exclude_patterns` 匹配 URL path/query，不匹配完整 URL。
- 例如 `":"` 可以排除 Wikipedia 的 `Category:`、`File:` 等 namespace 页面，但不会误伤 `https:`。

## 语义过滤

语义过滤发生在网页抓取之后、继续扩展链接之前。

逻辑是：

1. 页面先通过 URL 粗过滤。
2. 下载页面并抽取标题、正文和链接。
3. 用 `relevance_filter` 判断是否和主题相关。
4. 不相关页面会写入 `web_documents.jsonl`，但不会进入 `documents.jsonl`，也不会参与相似度计算或继续扩展链接。

示例：

```json
"relevance_filter": {
  "enabled": true,
  "query": "therapeutic antibodies, drug targets, medical indications, mechanisms of action, pharmacology, and antibody-related protein targets",
  "required_any": [
    "antibody",
    "antibodies",
    "monoclonal antibody",
    "therapeutic antibody",
    "drug",
    "pharmaceutical"
  ],
  "boost_any": [
    "medical uses",
    "mechanism of action",
    "pharmacology",
    "target",
    "antigen",
    "receptor",
    "cancer",
    "lymphoma",
    "autoimmune",
    "CD20",
    "HER2",
    "TNF",
    "PD-1"
  ],
  "exclude_title_exact": ["Mouse", "Human"],
  "exclude_any": [],
  "min_score": 3,
  "always_keep_depth0": true,
  "llm_mode": "never"
}
```

本地关键词过滤规则：

- `required_any`：必须命中至少一个，除非列表为空。
- `boost_any`：命中后提高分数。
- `exclude_title_exact`：标题精确命中则排除，适合排除 `Mouse`、`Human` 这类泛页面。
- `exclude_any`：正文或标题命中则排除。
- `min_score`：最低相关性分数。
- `always_keep_depth0`：是否总是保留 seed 页面，方便审计。

## 可选小模型复核

默认：

```json
"llm_mode": "never"
```

不会调用模型。

如果需要对边界页面使用小模型复核，可以改成：

```json
"llm_mode": "fallback",
"llm_model": "gpt-5.4-mini",
"llm_threshold": 0.65,
"max_llm_calls": 20
```

含义：

- `never`：从不调用模型。
- `fallback`：只有本地关键词分数接近阈值时才调用模型。
- `always`：每个候选页面都调用模型，不建议大规模使用。
- `llm_model`：使用的小模型名。
- `max_llm_calls`：单次运行最多调用次数，防止费用失控。

调用模型前需要设置：

```bash
export OPENAI_API_KEY="你的 key"
```

模型判定结果会进入 `web_documents.jsonl` 的 `relevance.llm` 字段，并缓存到输出目录的 `.cache/llm_relevance`。

## 相似度检测

进入 `documents.jsonl` 的文本会被统一切词并计算 TF-IDF cosine similarity。

配置示例：

```json
"similarity": {
  "threshold": 0.72,
  "max_pairs": 200,
  "min_tokens": 15
}
```

字段含义：

- `threshold`：相似度阈值，越高越严格。
- `max_pairs`：最多输出多少对。
- `min_tokens`：文本块最少 token 数，太短的不参与比较。

结果写入 `similarity_pairs.csv`。

## 当前 demo

已经生成过两个小样例：

- `outputs/demo_small`：未启用语义过滤前的效果。
- `outputs/demo_semantic`：启用语义过滤后的效果。

语义过滤 demo 的效果：

```text
web_documents=5
relevant_web_documents=3
filtered_web_documents=2
text_documents=22
```

其中 `Mouse` 和 `Human` 会保留在 `web_documents.jsonl` 中作为审计记录，但不会进入相似度语料。

## 测试

```bash
python3 -m unittest discover
```

当前测试覆盖：

- 药物名输入读取。
- Wiki 章节选择和 wikitext 清洗。
- 靶点规则解析。
- UniProt 字段解析。
- scope 配置解析。
- URL 过滤和跳转控制。
- 语义过滤。
- 文本相似度。
- crawl pipeline 输出文件。
