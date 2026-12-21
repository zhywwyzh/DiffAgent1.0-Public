#!/usr/bin/env bash
set -euo pipefail

############################################
# 自动进入项目根目录
############################################

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

############################################
# 配置区
############################################

# 知识库目录
KB_DIR="./data/rag/docs"

# 查询问题
QUERY="EGO Planner中 planning_horizon 为什么必须设置为 sensing horizon 的1.5倍以上？"

# 输出目录
OUTPUT_DIR="./rag_demo_output"

# RAG 根目录（注意：这里不是 index 目录）
RAG_ROOT_DIR="./data/rag"
INDEX_DIR="$RAG_ROOT_DIR/index"

############################################
# LLM服务配置
############################################

export RAG_LLM_BASE_URL="${RAG_LLM_BASE_URL:-http://127.0.0.1:2236/v1}"
export RAG_LLM_API_KEY="${RAG_LLM_API_KEY:-EMPTY}"

############################################
# Embedding服务配置
############################################

export RAG_EMBEDDING_BASE_URL="${RAG_EMBEDDING_BASE_URL:-http://127.0.0.1:50949/v1}"
export RAG_EMBEDDING_API_KEY="${RAG_EMBEDDING_API_KEY:-EMPTY}"
export RAG_EMBEDDING_MODEL="${RAG_EMBEDDING_MODEL:-Qwen3-Embedding-8B}"
export RAG_EMBEDDING_DIM="${RAG_EMBEDDING_DIM:-4096}"
export RAG_EMBEDDING_BATCH_SIZE="${RAG_EMBEDDING_BATCH_SIZE:-32}"

############################################
# Ingest 参数
############################################

export RAG_DATA_DIR="${RAG_DATA_DIR:-$RAG_ROOT_DIR}"
export RAG_INGEST_MAX_WORKERS="${RAG_INGEST_MAX_WORKERS:-8}"
export RAG_INGEST_COMMIT_CHUNK_BATCH="${RAG_INGEST_COMMIT_CHUNK_BATCH:-256}"
export RAG_SKIP_UNCHANGED="${RAG_SKIP_UNCHANGED:-true}"

############################################
# 初始化目录
############################################

mkdir -p "$OUTPUT_DIR"
mkdir -p "$RAG_DATA_DIR"
mkdir -p "$INDEX_DIR"

############################################
# 强制使用当前仓库源码，避免命中旧的已安装 copaw
############################################

export PYTHONPATH="$PROJECT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
COPAW_CMD="python -m copaw"

############################################
# 检查知识库目录
############################################

if [ ! -d "$KB_DIR" ]; then
    echo "ERROR: Knowledge base directory not found: $KB_DIR"
    exit 1
fi

echo "======================================="
echo "RAG Ingest Start"
echo "Knowledge Base: $KB_DIR"
echo "RAG Root Directory: $RAG_DATA_DIR"
echo "Index Directory: $INDEX_DIR"
echo "Embedding Batch Size: $RAG_EMBEDDING_BATCH_SIZE"
echo "Prepare Workers: $RAG_INGEST_MAX_WORKERS"
echo "Commit Chunk Batch: $RAG_INGEST_COMMIT_CHUNK_BATCH"
echo "Skip Unchanged: $RAG_SKIP_UNCHANGED"
echo "======================================="

############################################
# 批量 ingest 文档（单进程 + 并行 prepare + 批量 embed）
############################################

echo "Running batch ingest..."

$COPAW_CMD rag ingest-many "$KB_DIR" \
    --recursive \
    --max-workers "$RAG_INGEST_MAX_WORKERS" \
    --commit-chunk-batch "$RAG_INGEST_COMMIT_CHUNK_BATCH" \
    > "$OUTPUT_DIR/ingest.json"

############################################
# 执行检索
############################################

echo "Running retrieval..."

$COPAW_CMD rag retrieve \
    --query "$QUERY" \
    --top-k 5 \
    > "$OUTPUT_DIR/retrieve.json"

############################################
# RAG回答
############################################

echo "Running answer generation..."

$COPAW_CMD rag answer \
    --query "$QUERY" \
    --top-k 5 \
    > "$OUTPUT_DIR/answer.json"

############################################
# 输出统计
############################################

echo "Collecting stats..."

$COPAW_CMD rag stats \
    > "$OUTPUT_DIR/stats.json"

############################################
# 完成
############################################

echo "======================================="
echo "RAG Pipeline Finished"
echo "Index saved to: $INDEX_DIR"
echo "Outputs saved to: $OUTPUT_DIR"
echo "======================================="
