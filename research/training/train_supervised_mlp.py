# research/training/train_supervised_mlp.py
"""Huấn luyện có giám sát (Supervised Learning) cho mô hình MLP Cờ Tư Lệnh (Level 5).

Chức năng:
1. Tải tập dữ liệu đã phân chia theo ván từ `supervised_dataset.npz`.
2. Huấn luyện mạng ValueMLP (MSE Loss) hoặc PolicyMLP (Cross-Entropy Loss) trên GPU/CPU.
3. Ghi nhận đường cong học tập (Learning Curves): Train Loss, Validation Loss qua từng Epoch.
4. Đánh giá độc lập trên tập Test Set (không thiên lệch).
5. Lưu checkpoint tối ưu và xuất biểu đồ phục vụ Báo cáo Cuối kỳ (BCCK).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import time
import matplotlib.pyplot as plt
import numpy as np

# Thiết lập đường dẫn import
_script_dir = Path(__file__).resolve().parent
_root = _script_dir.parent.parent
if str(_root / "packages" / "commander_game_engine") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "commander_game_engine"))
if str(_root / "packages" / "agents") not in sys.path:
    sys.path.insert(0, str(_root / "packages" / "agents"))

try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
    from torch.utils.data import DataLoader, TensorDataset
except ImportError:
    torch = None

from agents.mlp_model import (
    ACTION_SPACE_SIZE,
    FEATURE_DIM,
    DualMLP,
    PolicyMLP,
    ValueMLP,
    save_mlp_checkpoint,
)


def train_supervised_mlp(
    dataset_path: str | Path = "research/datasets/supervised_dataset.npz",
    model_type: str = "ValueMLP",  # 'ValueMLP', 'PolicyMLP', 'DualMLP'
    output_dir: str | Path = "research/results/13_test_neural_agent",
    epochs: int = 25,
    batch_size: int = 256,
    learning_rate: float = 1e-3,
    device: str = "auto",
) -> dict[str, Any]:
    if torch is None:
        raise RuntimeError("PyTorch is required for training")

    if device == "auto":
        dev = "cuda" if torch.cuda.is_available() else "cpu"
    else:
        dev = device

    print(f"=== KHỞI CHẠY HUẤN LUYỆN SUPERVISED LEARNING [{model_type.upper()}] TRÊN THIẾT BỊ: {dev.upper()} ===")

    # 1. Tải tập dữ liệu
    data_file = Path(dataset_path)
    if not data_file.exists():
        raise FileNotFoundError(f"Không tìm thấy tập dữ liệu tại: {data_file}")

    npz = np.load(data_file)
    X_train, y_val_train, y_act_train = npz["X_train"], npz["y_val_train"], npz["y_act_train"]
    X_val, y_val_val, y_act_val = npz["X_val"], npz["y_val_val"], npz["y_act_val"]
    X_test, y_val_test, y_act_test = npz["X_test"], npz["y_val_test"], npz["y_act_test"]

    print(f"Kích thước dữ liệu:")
    print(f"  - Train: {len(X_train)} mẫu")
    print(f"  - Val:   {len(X_val)} mẫu")
    print(f"  - Test:  {len(X_test)} mẫu")

    # 2. Khởi tạo DataLoaders
    if model_type == "ValueMLP":
        train_ds = TensorDataset(torch.from_numpy(X_train).float(), torch.from_numpy(y_val_train).float())
        val_ds = TensorDataset(torch.from_numpy(X_val).float(), torch.from_numpy(y_val_val).float())
        test_ds = TensorDataset(torch.from_numpy(X_test).float(), torch.from_numpy(y_val_test).float())
        model = ValueMLP(input_dim=FEATURE_DIM).to(dev)
        criterion = nn.MSELoss()
    elif model_type == "PolicyMLP":
        train_ds = TensorDataset(torch.from_numpy(X_train).float(), torch.from_numpy(y_act_train).long())
        val_ds = TensorDataset(torch.from_numpy(X_val).float(), torch.from_numpy(y_act_val).long())
        test_ds = TensorDataset(torch.from_numpy(X_test).float(), torch.from_numpy(y_act_test).long())
        model = PolicyMLP(input_dim=FEATURE_DIM, action_dim=ACTION_SPACE_SIZE).to(dev)
        criterion = nn.CrossEntropyLoss()
    else:  # DualMLP
        train_ds = TensorDataset(torch.from_numpy(X_train).float(), torch.from_numpy(y_val_train).float(), torch.from_numpy(y_act_train).long())
        val_ds = TensorDataset(torch.from_numpy(X_val).float(), torch.from_numpy(y_val_val).float(), torch.from_numpy(y_act_val).long())
        test_ds = TensorDataset(torch.from_numpy(X_test).float(), torch.from_numpy(y_val_test).float(), torch.from_numpy(y_act_test).long())
        model = DualMLP(input_dim=FEATURE_DIM, action_dim=ACTION_SPACE_SIZE).to(dev)
        criterion_val = nn.MSELoss()
        criterion_pol = nn.CrossEntropyLoss()

    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=batch_size, shuffle=False)
    test_loader = DataLoader(test_ds, batch_size=batch_size, shuffle=False)

    optimizer = optim.AdamW(model.parameters(), lr=learning_rate, weight_decay=1e-4)
    scheduler = optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)

    # 3. Vòng lặp huấn luyện
    history: dict[str, list[float]] = {
        "train_loss": [],
        "val_loss": [],
    }
    best_val_loss = float("inf")
    best_weights = None

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    ckpt_dir = _root / "research" / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    best_ckpt_file = ckpt_dir / f"best_supervised_{model_type.lower()}.pt"

    t_start = time.perf_counter()

    for ep in range(1, epochs + 1):
        model.train()
        train_losses = []

        if model_type == "DualMLP":
            for bx, by_v, by_a in train_loader:
                bx, by_v, by_a = bx.to(dev), by_v.to(dev), by_a.to(dev)
                optimizer.zero_grad()
                logits, pred_v = model(bx)
                loss_v = criterion_val(pred_v, by_v)
                loss_a = criterion_pol(logits, by_a)
                total_loss = loss_v + loss_a
                total_loss.backward()
                optimizer.step()
                train_losses.append(total_loss.item())
        else:
            for bx, by in train_loader:
                bx, by = bx.to(dev), by.to(dev)
                optimizer.zero_grad()
                pred = model(bx)
                loss = criterion(pred, by)
                loss.backward()
                optimizer.step()
                train_losses.append(loss.item())

        scheduler.step()

        # Validation
        model.eval()
        val_losses = []
        with torch.no_grad():
            if model_type == "DualMLP":
                for bx, by_v, by_a in val_loader:
                    bx, by_v, by_a = bx.to(dev), by_v.to(dev), by_a.to(dev)
                    logits, pred_v = model(bx)
                    loss = criterion_val(pred_v, by_v) + criterion_pol(logits, by_a)
                    val_losses.append(loss.item())
            else:
                for bx, by in val_loader:
                    bx, by = bx.to(dev), by.to(dev)
                    pred = model(bx)
                    loss = criterion(pred, by)
                    val_losses.append(loss.item())

        mean_train = float(np.mean(train_losses))
        mean_val = float(np.mean(val_losses)) if val_losses else mean_train

        history["train_loss"].append(mean_train)
        history["val_loss"].append(mean_val)

        if mean_val < best_val_loss:
            best_val_loss = mean_val
            save_mlp_checkpoint(
                model,
                best_ckpt_file,
                metadata={"epoch": ep, "val_loss": best_val_loss, "model_type": model_type},
            )

        if ep % 5 == 0 or ep == epochs:
            print(f"Epoch [{ep:02d}/{epochs:02d}] - Train Loss: {mean_train:.4f} - Val Loss: {mean_val:.4f}")

    total_time = time.perf_counter() - t_start
    print(f"Huấn luyện hoàn tất trong {total_time:.1f}s. Checkpoint tốt nhất tại: {best_ckpt_file}")

    # 4. Đánh giá trên Test Set độc lập
    model.eval()
    test_losses = []
    with torch.no_grad():
        if model_type == "DualMLP":
            for bx, by_v, by_a in test_loader:
                bx, by_v, by_a = bx.to(dev), by_v.to(dev), by_a.to(dev)
                logits, pred_v = model(bx)
                test_losses.append((criterion_val(pred_v, by_v) + criterion_pol(logits, by_a)).item())
        else:
            for bx, by in test_loader:
                bx, by = bx.to(dev), by.to(dev)
                test_losses.append(criterion(model(bx), by).item())
    test_loss = float(np.mean(test_losses)) if test_losses else 0.0
    print(f"=== ĐÁNH GIÁ ĐỘC LẬP TRÊN TEST SET: Loss = {test_loss:.4f} ===")

    # 5. Vẽ và xuất biểu đồ Đường cong học tập (Learning Curves)
    fig_dir = out_path / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    curve_fig_path = fig_dir / "fig_learning_curves.png"

    plt.figure(figsize=(8, 5), dpi=300)
    plt.plot(range(1, epochs + 1), history["train_loss"], label="Train Loss", color="#1f77b4", lw=2)
    plt.plot(range(1, epochs + 1), history["val_loss"], label="Validation Loss", color="#ff7f0e", lw=2, linestyle="--")
    plt.axvline(x=epochs, color="gray", linestyle=":", alpha=0.6)
    plt.title(f"Đường cong học tập Supervised Learning ({model_type})", fontsize=13, fontweight="bold")
    plt.xlabel("Epoch", fontsize=11)
    plt.ylabel("Loss", fontsize=11)
    plt.grid(True, alpha=0.3)
    plt.legend(fontsize=11)
    plt.tight_layout()
    plt.savefig(curve_fig_path)
    plt.close()
    print(f"Đã lưu biểu đồ đường cong học tập tại: {curve_fig_path}")

    # Đồng bộ sang BCCK/img/
    bcck_img = _root / "BCCK" / "img" / "fig_nn_learning_curves.png"
    if (_root / "BCCK" / "img").exists():
        import shutil
        shutil.copy2(curve_fig_path, bcck_img)

    return {
        "model_type": model_type,
        "best_val_loss": best_val_loss,
        "test_loss": test_loss,
        "checkpoint": str(best_ckpt_file),
        "curve_fig": str(curve_fig_path),
        "history": history,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train Supervised MLP for Commander Chess AI.")
    parser.add_argument("--dataset", type=str, default="research/datasets/supervised_dataset.npz")
    parser.add_argument("--model_type", type=str, default="ValueMLP", choices=["ValueMLP", "PolicyMLP", "DualMLP"])
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--batch_size", type=int, default=256)
    parser.add_argument("--lr", type=float, default=1e-3)
    args = parser.parse_args()

    train_supervised_mlp(
        dataset_path=args.dataset,
        model_type=args.model_type,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.lr,
    )
