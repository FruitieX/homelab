{ pkgs ? import (fetchTarball {
    # nixos-unstable, 2026-12-31. Keep kubectl and talosctl within one
    # minor of the cluster as the upgrade plans roll out.
    url = "https://github.com/NixOS/nixpkgs/archive/11059ad89cac3bcc4be50a035eeceb52e0545eec.tar.gz";
    sha256 = "sha256-TbqgSnCgbXo0j6r/7eFWSHj5cYQFL4CGfG7kNivfRgU=";
  }) {}
}:
pkgs.mkShell {
  name = "homelab";
  buildInputs = with pkgs; [
    gnupg
    kubectl
    sops
    fluxcd
    talosctl
    sshpass
    pre-commit
    (python3.withPackages (ps: [ ps.pyyaml ]))
    kustomize
    kubeconform
    kubernetes-helm
    jq
    yq-go
  ];
}
