from src.utils.config import setup_environment
from src.utils.llm_factory import list_available_models

if __name__ == "__main__":
    # If run as a script, just print the list
    setup_environment()
    models = list_available_models.invoke({})
    print("\n--- Available Google GenAI Models ---")
    for m in models:
        print(f"  - {m}")
    print("-------------------------------------\n")
