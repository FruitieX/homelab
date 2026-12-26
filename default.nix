{ pkgs ? import (fetchTarball {
    # nixos-unstable, 2026-12-26. Keep kubectl and talosctl within one
    # minor of the cluster as the upgrade plans roll out.
    url = "https://github.com/NixOS/nixpkgs/archive/cdaea047fcab9e534ffff5011e32872ec500665d.tar.gz";
    sha256 = "sha256-2rvXFYkA23euPm2t5DRYd3QPDFRqZ29gRciOCJCUpuU=";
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
