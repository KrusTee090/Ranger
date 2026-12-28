from core.health_evaluator import evaluate_health

result = evaluate_health({
    "timestamp": "test",
    "providers": {},
    "measurements": {},
    "gpus": [],
    "sensors": [],
    "storage": {},
})

print("Evaluator:", result["evaluator"])
print("Subsystems:")
for name, data in result["subsystems"].items():
    print(f"  {name}: {data['status']}")

print("Read only:", result["read_only"])
print("Overall status present:", "overall_status" in result)
