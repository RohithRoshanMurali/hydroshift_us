"""The fixed Stage 06 regional weather and terrain network."""

import torch
from torch import nn


class RegionalLSTM(nn.Module):
    def __init__(self):
        super().__init__()
        self.weather = nn.LSTM(5, 64, num_layers=1, batch_first=True, dropout=0.0)
        self.terrain = nn.Sequential(nn.Linear(2, 8), nn.ReLU())
        self.head = nn.Sequential(nn.Linear(72, 32), nn.ReLU(), nn.Linear(32, 1))

    def forward(self, weather, terrain):
        _, (last, _) = self.weather(weather)
        return self.head(torch.cat((last[0], self.terrain(terrain)), dim=1))


def optimizer_for(model):
    return torch.optim.AdamW(model.parameters(), lr=0.001, weight_decay=0.0001,
                             betas=(0.9, 0.999), eps=1e-8, foreach=False, fused=False)


def training_step(model, optimizer, weather, terrain, target, weight):
    optimizer.zero_grad(set_to_none=True)
    loss = (weight * (model(weather, terrain) - target).square()).mean()
    loss.backward()
    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=True, foreach=False)
    optimizer.step()
    return loss.detach()
