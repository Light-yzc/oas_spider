from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from .crawl_pipeline import run_crawl_pipeline
from .discovery import WikiDiscoveryClient
from .http_cache import HttpClient
from .ncbi_gene import NCBIGeneClient
from .oas_enrich import run_oas_enrichment
from .oas_knowledge import run_oas_knowledge
from .oas_protein_uniprot import OASUniProtClient, run_oas_protein_uniprot
from .oas_protein_wiki import WikiPageLookupClient, run_oas_protein_wiki
from .oas_tools import export_oas_docs, inspect_oas
from .pipeline import read_drug_names, run_pipeline
from .relevance import RelevanceFilter
from .scope import SimilarityConfig, load_scope
from .targets import TargetResolver, load_manual_targets
from .thera_match import DEFAULT_THERASABDAB_CSV_URL, run_oas_therapeutic_mapping
from .uniprot import UniProtClient
from .web_crawler import UrlCrawler
from .wiki import WikiClient


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bio_spider",
        description="Fetch drug/antibody Wiki medical text and UniProt target annotations.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run the extraction workflow.")
    run_parser.add_argument("--input", required=True, help="TXT drug list or CSV with a name column.")
    run_parser.add_argument("--out", required=True, help="Output directory.")
    run_parser.add_argument(
        "--lang",
        default="en,zh",
        help="Comma-separated Wikipedia language priority. Default: en,zh",
    )
    run_parser.add_argument(
        "--manual-targets",
        default=None,
        help="Optional CSV with drug_name,target_symbol,target_alias.",
    )
    run_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    run_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )

    crawl_parser = subparsers.add_parser(
        "crawl",
        help="Discover entities from a scope config, crawl source URLs/APIs, and compare text similarity.",
    )
    crawl_parser.add_argument("--scope", required=True, help="JSON scope config.")
    crawl_parser.add_argument("--out", required=True, help="Output directory.")
    crawl_parser.add_argument(
        "--manual-targets",
        default=None,
        help="Optional CSV with drug_name,target_symbol,target_alias.",
    )
    crawl_parser.add_argument(
        "--max-entities",
        type=int,
        default=None,
        help="Override the scope max_entities value for quick test runs.",
    )
    crawl_parser.add_argument(
        "--similarity-threshold",
        type=float,
        default=None,
        help="Override the scope similarity.threshold value.",
    )
    crawl_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    crawl_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )

    inspect_parser = subparsers.add_parser(
        "oas-inspect",
        help="Profile an OAS paired antibody table and identify usable keys/fields.",
    )
    inspect_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    inspect_parser.add_argument("--out", required=True, help="Output directory.")
    inspect_parser.add_argument("--schema", default=None, help="Optional OAS processed schema CSV.")
    inspect_parser.add_argument(
        "--max-rows",
        type=int,
        default=None,
        help="Optional maximum rows to profile. Omit to scan the whole input.",
    )
    inspect_parser.add_argument(
        "--sample-size",
        type=int,
        default=20,
        help="Number of raw sample records to save. Default: 20",
    )

    export_parser = subparsers.add_parser(
        "oas-export-docs",
        help="Export OAS paired records into normalized rows, bilingual text, and classification labels.",
    )
    export_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    export_parser.add_argument("--out", required=True, help="Output directory.")
    export_parser.add_argument(
        "--max-records",
        type=int,
        default=None,
        help="Optional maximum complete paired records to export.",
    )
    export_parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="Export records even when heavy/light sequence is incomplete.",
    )

    enrich_parser = subparsers.add_parser(
        "oas-enrich",
        help="Join OAS records to a trusted antibody-name/target mapping and run Wiki/UniProt enrichment.",
    )
    enrich_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    enrich_parser.add_argument("--mapping", required=True, help="CSV mapping with join key plus antibody name or target.")
    enrich_parser.add_argument("--out", required=True, help="Output directory.")
    enrich_parser.add_argument(
        "--join-key",
        default="antibody_id",
        help="Column used to join OAS records to mapping. Default: antibody_id",
    )
    enrich_parser.add_argument(
        "--lang",
        default="en,zh",
        help="Comma-separated Wikipedia language priority. Default: en,zh",
    )
    enrich_parser.add_argument(
        "--manual-targets",
        default=None,
        help="Optional CSV with drug_name,target_symbol,target_alias.",
    )
    enrich_parser.add_argument("--max-records", type=int, default=None, help="Optional maximum mapped records.")
    enrich_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    enrich_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )

    map_parser = subparsers.add_parser(
        "oas-map-therapeutics",
        help="Map OAS paired records to Thera-SAbDab therapeutics by heavy/light sequence evidence.",
    )
    map_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    map_parser.add_argument("--out", required=True, help="Output directory.")
    map_parser.add_argument(
        "--join-key",
        default="antibody_id",
        help="Column to write as the mapping join key. Default: antibody_id",
    )
    map_parser.add_argument(
        "--thera-csv",
        default=None,
        help="Optional local Thera-SAbDab CSV. If omitted, the current OPIG CSV is downloaded and cached.",
    )
    map_parser.add_argument(
        "--thera-url",
        default=DEFAULT_THERASABDAB_CSV_URL,
        help="Thera-SAbDab CSV URL used when --thera-csv is omitted.",
    )
    map_parser.add_argument("--max-records", type=int, default=None, help="Optional maximum OAS rows to scan.")
    map_parser.add_argument(
        "--min-identity",
        type=float,
        default=1.0,
        help="Minimum ungapped identity per matched chain. Default: 1.0",
    )
    map_parser.add_argument(
        "--min-coverage",
        type=float,
        default=1.0,
        help="Minimum shorter/longer chain coverage. Default: 1.0",
    )
    map_parser.add_argument(
        "--min-matched-chains",
        type=int,
        default=2,
        choices=[1, 2],
        help="Require one or both chains to pass thresholds. Default: 2",
    )
    map_parser.add_argument(
        "--top-k",
        type=int,
        default=3,
        help="Number of candidate therapeutic matches to write per OAS row. Default: 3",
    )
    map_parser.add_argument(
        "--kmer-size",
        type=int,
        default=9,
        help="K-mer size for near-match candidate retrieval. Default: 9",
    )
    map_parser.add_argument(
        "--candidate-limit",
        type=int,
        default=200,
        help="Maximum k-mer candidates per chain before scoring. Default: 200",
    )
    map_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    map_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )

    protein_wiki_parser = subparsers.add_parser(
        "oas-protein-wiki",
        help="Extract OAS V/D/J protein or gene calls and fetch matching Wikipedia pages.",
    )
    protein_wiki_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    protein_wiki_parser.add_argument("--out", required=True, help="Output directory.")
    protein_wiki_parser.add_argument(
        "--lang",
        default="en,zh",
        help="Comma-separated Wikipedia language priority. Default: en,zh",
    )
    protein_wiki_parser.add_argument("--max-records", type=int, default=None, help="Optional maximum OAS rows to scan.")
    protein_wiki_parser.add_argument(
        "--max-candidates",
        type=int,
        default=None,
        help="Optional maximum deduplicated OAS gene/protein candidates to query.",
    )
    protein_wiki_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    protein_wiki_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )

    protein_uniprot_parser = subparsers.add_parser(
        "oas-protein-uniprot",
        help="Extract OAS V/D/J protein or gene calls and fetch matching UniProt protein records.",
    )
    protein_uniprot_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    protein_uniprot_parser.add_argument("--out", required=True, help="Output directory.")
    protein_uniprot_parser.add_argument(
        "--organism-id",
        default=None,
        help="Optional UniProt organism_id override. Inferred from OAS species when omitted.",
    )
    protein_uniprot_parser.add_argument(
        "--reviewed",
        default="true",
        choices=["true", "false", "any"],
        help="UniProt reviewed filter. Default: true. Use 'any' for broader OAS knowledge coverage.",
    )
    protein_uniprot_parser.add_argument("--max-records", type=int, default=None, help="Optional maximum OAS rows to scan.")
    protein_uniprot_parser.add_argument(
        "--max-candidates",
        type=int,
        default=None,
        help="Optional maximum deduplicated OAS gene/protein candidates to query.",
    )
    protein_uniprot_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    protein_uniprot_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )

    knowledge_parser = subparsers.add_parser(
        "oas-knowledge",
        help="Run the combined OAS -> UniProt -> optional Wiki -> knowledge text chain.",
    )
    knowledge_parser.add_argument("--input", required=True, help="OAS CSV/CSV.GZ/TSV/TSV.GZ/JSONL/Parquet input.")
    knowledge_parser.add_argument("--out", required=True, help="Output directory.")
    knowledge_parser.add_argument(
        "--organism-id",
        default=None,
        help="Optional UniProt organism_id override. Inferred from OAS species when omitted.",
    )
    knowledge_parser.add_argument(
        "--reviewed",
        default="true",
        choices=["true", "false", "any"],
        help="UniProt reviewed filter. Default: true. Use 'any' for broader OAS knowledge coverage.",
    )
    knowledge_parser.add_argument(
        "--lang",
        default="en,zh",
        help="Comma-separated Wikipedia language priority for supplemental background. Default: en,zh",
    )
    knowledge_parser.add_argument(
        "--no-wiki",
        action="store_true",
        help="Disable supplemental Wikipedia background lookup.",
    )
    knowledge_parser.add_argument(
        "--no-ncbi-gene",
        action="store_true",
        help="Disable supplemental NCBI Gene lookup.",
    )
    knowledge_parser.add_argument(
        "--include-generated-text",
        action="store_true",
        help="Include generated knowledge_text_en/knowledge_text_zh fields. Default: disabled.",
    )
    knowledge_parser.add_argument("--max-records", type=int, default=None, help="Optional maximum OAS rows to scan.")
    knowledge_parser.add_argument(
        "--max-candidates",
        type=int,
        default=None,
        help="Optional maximum deduplicated OAS gene/protein candidates to query.",
    )
    knowledge_parser.add_argument(
        "--min-interval",
        type=float,
        default=0.25,
        help="Minimum seconds between uncached HTTP requests. Default: 0.25",
    )
    knowledge_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds. Default: 30",
    )
    knowledge_parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of worker threads for per-candidate knowledge lookups. Default: 4",
    )
    return parser


def parse_languages(raw: str) -> list[str]:
    languages = [part.strip() for part in raw.split(",") if part.strip()]
    if not languages:
        raise ValueError("--lang must include at least one language code")
    return languages


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    output_dir = Path(args.out)
    manual_targets = {}
    if hasattr(args, "manual_targets") and args.manual_targets:
        manual_path = Path(args.manual_targets)
        if manual_path.exists():
            manual_targets = load_manual_targets(manual_path)
        else:
            print(
                f"warning: manual target file not found, continuing without it: {manual_path}",
                file=sys.stderr,
            )

    if args.command == "oas-inspect":
        profile = inspect_oas(
            input_path=Path(args.input),
            output_dir=output_dir,
            schema_path=Path(args.schema) if args.schema else None,
            max_rows=args.max_rows,
            sample_size=args.sample_size,
        )
        print(
            "done: "
            f"rows_profiled={profile['rows_profiled']}, columns={profile['columns']}, "
            f"output={output_dir}"
        )
        return 0

    if args.command == "oas-export-docs":
        manifest = export_oas_docs(
            input_path=Path(args.input),
            output_dir=output_dir,
            max_records=args.max_records,
            min_complete=not args.allow_incomplete,
        )
        print(
            "done: "
            f"scanned={manifest['scanned_records']}, exported={manifest['exported_records']}, "
            f"skipped_incomplete={manifest['skipped_incomplete']}, output={output_dir}"
        )
        return 0

    if args.command == "oas-enrich":
        http_client = HttpClient(
            cache_dir=output_dir / ".cache" / "http",
            min_interval=args.min_interval,
            timeout=args.timeout,
        )
        manifest = run_oas_enrichment(
            input_path=Path(args.input),
            mapping_path=Path(args.mapping),
            output_dir=output_dir,
            join_key=args.join_key,
            languages=parse_languages(args.lang),
            wiki_client=WikiClient(http_client),
            target_resolver=TargetResolver(manual_targets),
            uniprot_client=UniProtClient(http_client),
            max_records=args.max_records,
        )
        print(
            "done: "
            f"matched={manifest['matched_records']}, exported={manifest['exported_records']}, "
            f"ok={manifest['ok']}, need_review={manifest['needs_review']}, output={output_dir}"
        )
        return 0

    if args.command == "oas-map-therapeutics":
        http_client = None
        if not args.thera_csv:
            http_client = HttpClient(
                cache_dir=output_dir / ".cache" / "http",
                min_interval=args.min_interval,
                timeout=args.timeout,
            )
        manifest = run_oas_therapeutic_mapping(
            input_path=Path(args.input),
            output_dir=output_dir,
            join_key=args.join_key,
            thera_csv_path=Path(args.thera_csv) if args.thera_csv else None,
            thera_url=args.thera_url,
            http_client=http_client,
            max_records=args.max_records,
            min_identity=args.min_identity,
            min_coverage=args.min_coverage,
            min_matched_chains=args.min_matched_chains,
            top_k=args.top_k,
            kmer_size=args.kmer_size,
            candidate_limit=args.candidate_limit,
        )
        print(
            "done: "
            f"scanned={manifest['scanned_records']}, accepted={manifest['accepted_mappings']}, "
            f"ambiguous={manifest['ambiguous_records']}, unmatched={manifest['unmatched_records']}, "
            f"output={output_dir}"
        )
        return 0

    if args.command == "oas-protein-wiki":
        http_client = HttpClient(
            cache_dir=output_dir / ".cache" / "http",
            min_interval=args.min_interval,
            timeout=args.timeout,
        )
        manifest = run_oas_protein_wiki(
            input_path=Path(args.input),
            output_dir=output_dir,
            wiki_client=WikiPageLookupClient(http_client),
            languages=parse_languages(args.lang),
            max_records=args.max_records,
            max_candidates=args.max_candidates,
        )
        print(
            "done: "
            f"candidates={manifest['candidate_count']}, queried={manifest['queried_candidates']}, "
            f"wiki_ok={manifest['wiki_ok']}, wiki_missing={manifest['wiki_missing']}, output={output_dir}"
        )
        return 0

    if args.command == "oas-protein-uniprot":
        http_client = HttpClient(
            cache_dir=output_dir / ".cache" / "http",
            min_interval=args.min_interval,
            timeout=args.timeout,
        )
        manifest = run_oas_protein_uniprot(
            input_path=Path(args.input),
            output_dir=output_dir,
            uniprot_client=OASUniProtClient(http_client),
            organism_id=args.organism_id,
            reviewed=args.reviewed,
            max_records=args.max_records,
            max_candidates=args.max_candidates,
        )
        print(
            "done: "
            f"candidates={manifest['candidate_count']}, queried={manifest['queried_candidates']}, "
            f"uniprot_ok={manifest['uniprot_ok']}, missing={manifest['uniprot_missing']}, "
            f"ambiguous={manifest['uniprot_ambiguous']}, organism_id={manifest['organism_id']}, "
            f"output={output_dir}"
        )
        return 0

    if args.command == "oas-knowledge":
        http_client = HttpClient(
            cache_dir=output_dir / ".cache" / "http",
            min_interval=args.min_interval,
            timeout=args.timeout,
        )
        include_wiki = not args.no_wiki
        include_ncbi_gene = not args.no_ncbi_gene
        manifest = run_oas_knowledge(
            input_path=Path(args.input),
            output_dir=output_dir,
            uniprot_client=OASUniProtClient(http_client),
            ncbi_gene_client=NCBIGeneClient(http_client) if include_ncbi_gene else None,
            wiki_client=WikiPageLookupClient(http_client) if include_wiki else None,
            languages=parse_languages(args.lang),
            organism_id=args.organism_id,
            reviewed=args.reviewed,
            include_ncbi_gene=include_ncbi_gene,
            include_wiki=include_wiki,
            include_generated_text=args.include_generated_text,
            max_records=args.max_records,
            max_candidates=args.max_candidates,
            workers=args.workers,
        )
        print(
            "done: "
            f"candidates={manifest['candidate_count']}, queried={manifest['queried_candidates']}, "
            f"knowledge_ok={manifest['knowledge_ok']}, missing={manifest['knowledge_missing']}, "
            f"organism_id={manifest['organism_id']}, output={output_dir}"
        )
        return 0

    http_client = HttpClient(
        cache_dir=output_dir / ".cache" / "http",
        min_interval=args.min_interval,
        timeout=args.timeout,
    )
    wiki_client = WikiClient(http_client)
    target_resolver = TargetResolver(manual_targets)
    uniprot_client = UniProtClient(http_client)

    if args.command == "run":
        input_path = Path(args.input)
        languages = parse_languages(args.lang)
        drug_names = read_drug_names(input_path)
        summary = run_pipeline(
            drug_names=drug_names,
            output_dir=output_dir,
            languages=languages,
            wiki_client=wiki_client,
            target_resolver=target_resolver,
            uniprot_client=uniprot_client,
        )

        print(
            "done: "
            f"{summary.total} drugs, {summary.ok} ok, "
            f"{summary.needs_review} need review, output={output_dir}"
        )
        return 0

    if args.command == "crawl":
        scope = load_scope(Path(args.scope))
        if args.max_entities is not None:
            scope = replace(scope, max_entities=args.max_entities)
        if args.similarity_threshold is not None:
            scope = replace(
                scope,
                similarity=SimilarityConfig(
                    threshold=args.similarity_threshold,
                    max_pairs=scope.similarity.max_pairs,
                    min_tokens=scope.similarity.min_tokens,
                ),
            )
        crawl_summary = run_crawl_pipeline(
            scope=scope,
            output_dir=output_dir,
            wiki_discovery=WikiDiscoveryClient(http_client),
            wiki_client=wiki_client,
            target_resolver=target_resolver,
            uniprot_client=uniprot_client,
            url_crawler=UrlCrawler(
                http_client,
                relevance_filter=RelevanceFilter(
                    scope.relevance_filter,
                    cache_dir=output_dir / ".cache" / "llm_relevance",
                ),
            ),
        )
        print(
            "done: "
            f"scope={crawl_summary.scope_name}, entities={crawl_summary.entities}, "
            f"web_docs={crawl_summary.web_documents}, text_docs={crawl_summary.text_documents}, "
            f"similar_pairs={crawl_summary.similarity_pairs}, "
            f"ok={crawl_summary.ok}, need_review={crawl_summary.needs_review}, "
            f"output={output_dir}"
        )
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2
