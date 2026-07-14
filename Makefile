.PHONY: run docker-build docker-up docker-down k8s-apply k8s-delete

run:
	cd task-manager && python app.py

docker-build:
	cd task-manager && docker build -t taskmanager:latest .

docker-up:
	cd task-manager && docker compose up -d

docker-down:
	cd task-manager && docker compose down

k8s-apply:
	kubectl apply -f task-manager/k8s/

k8s-delete:
	kubectl delete -f task-manager/k8s/
