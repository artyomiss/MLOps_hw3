
from nimbus.seed import seed_all
from nimbus.agent.retrieval import index_documents

if __name__ == "__main__":
    seed_all()
    count = index_documents()
    print(f"Seed complete. Indexed chunks: {count}")
