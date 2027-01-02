//! Authority-scoped HTTP/2 clients for an external TLS signing key.
//! The provider supplies a public SPKI and signs CertificateVerify in hardware.
//! Create a fresh client and connection pool on certificate rotation.

use std::sync::Arc;

use rustls::client::Resumption;
use rustls::crypto::aws_lc_rs::{default_provider, kx_group};
use rustls::pki_types::ServerName;
use rustls::sign::{CertifiedKey, SingleCertAndKey};
use rustls::{ClientConfig, Error, RootCertStore, SignatureScheme};

use super::engine::Engine;

/// Chosen by trusted provisioning, never negotiated down on failure.
#[derive(Clone, Copy, Debug)]
pub enum Device {
  /// PIV with a P-384 signing key.
  Piv,
  /// TPM 2.0 with a non-migratable P-384 signing key.
  Tpm2,
  /// Secure Enclave with a P-256 signing key.
  AppleSecureEnclave,
}

/// One client identity for one server DNS name. No exported private key required.
pub struct DeviceClient {
  name: ServerName<'static>,
  config: Arc<ClientConfig>,
}

impl DeviceClient {
  /// Build a verified TLS 1.3 client. Hybrid key agreement is preferred.
  ///
  /// # Errors
  /// Rejects IP literals, missing or mismatched SPKI and unsupported signing schemes.
  pub fn new(host: &str, roots: RootCertStore, key: CertifiedKey, device: Device) -> Result<Self, Error> {
    let Ok(name @ ServerName::DnsName(_)) = ServerName::try_from(host.to_owned()) else {
      return Err(Error::UnsupportedNameType);
    };
    key.keys_match()?;
    let scheme = match device {
      Device::Piv | Device::Tpm2 => SignatureScheme::ECDSA_NISTP384_SHA384,
      Device::AppleSecureEnclave => SignatureScheme::ECDSA_NISTP256_SHA256,
    };
    if !key
      .key
      .choose_scheme(&[scheme])
      .is_some_and(|signer| signer.scheme() == scheme)
    {
      return Err(Error::General("incompatible device signing scheme".into()));
    }
    let mut provider = default_provider();
    provider.kx_groups = vec![kx_group::X25519MLKEM768, kx_group::X25519, kx_group::SECP384R1];
    let mut config = ClientConfig::builder_with_provider(Arc::new(provider))
      .with_protocol_versions(&[&rustls::version::TLS13])?
      .with_root_certificates(roots)
      .with_client_cert_resolver(Arc::new(SingleCertAndKey::from(key)));
    config.alpn_protocols = vec![b"h2".to_vec()];
    config.resumption = Resumption::disabled();
    Ok(Self {
      name,
      config: Arc::new(config),
    })
  }

  /// Start a fresh handshake for this client's original authority.
  ///
  /// # Errors
  /// Returns the underlying engine error when session creation fails.
  pub fn connect(&self) -> std::io::Result<Engine> {
    Engine::client(self.config.clone(), self.name.clone())
  }
}

#[cfg(all(test, not(miri)))]
mod tests {
  use super::*;
  use rcgen::{CertificateParams, KeyPair, PKCS_ECDSA_P256_SHA256, PKCS_ECDSA_P384_SHA384};
  use rustls::{ClientConnection, ServerConfig, ServerConnection, server::WebPkiClientVerifier};

  fn identity(alg: &'static rcgen::SignatureAlgorithm) -> CertifiedKey {
    let pair = KeyPair::generate_for(alg).unwrap();
    let cert = CertificateParams::new(vec!["localhost".to_string()])
      .unwrap()
      .self_signed(&pair)
      .unwrap();
    CertifiedKey::from_der(
      vec![cert.der().clone()],
      pair.serialize_der().try_into().unwrap(),
      &default_provider(),
    )
    .unwrap()
  }

  #[test]
  fn rejects_wrong_curve_and_mismatched_keys() {
    let mut key = identity(&PKCS_ECDSA_P256_SHA256);
    assert!(DeviceClient::new("localhost", RootCertStore::empty(), key.clone(), Device::Piv).is_err());
    key.key = identity(&PKCS_ECDSA_P256_SHA256).key;
    assert!(DeviceClient::new("localhost", RootCertStore::empty(), key, Device::AppleSecureEnclave).is_err());
  }

  #[test]
  fn authenticated_http2_on_all_profiles() {
    for (alg, device) in [
      (&PKCS_ECDSA_P384_SHA384, Device::Piv),
      (&PKCS_ECDSA_P384_SHA384, Device::Tpm2),
      (&PKCS_ECDSA_P256_SHA256, Device::AppleSecureEnclave),
    ] {
      let key = identity(alg);
      let server = identity(&PKCS_ECDSA_P384_SHA384);
      let mut trusted = RootCertStore::empty();
      trusted.add(server.cert[0].clone()).unwrap();
      let mut clients = RootCertStore::empty();
      clients.add(key.cert[0].clone()).unwrap();
      let mut config = ServerConfig::builder_with_provider(Arc::new(default_provider()))
        .with_protocol_versions(&[&rustls::version::TLS13])
        .unwrap()
        .with_client_cert_verifier(
          WebPkiClientVerifier::builder_with_provider(Arc::new(clients), Arc::new(default_provider()))
            .build()
            .unwrap(),
        )
        .with_cert_resolver(Arc::new(SingleCertAndKey::from(server)));
      config.alpn_protocols = vec![b"h2".to_vec()];
      let mut peer = ServerConnection::new(Arc::new(config)).unwrap();
      let client = DeviceClient::new("localhost", trusted, key.clone(), device).unwrap();
      client.connect().unwrap();
      let mut conn = ClientConnection::new(client.config, client.name).unwrap();
      for _ in 0..8 {
        let mut buf = Vec::new();
        conn.write_tls(&mut buf).unwrap();
        peer.read_tls(&mut &buf[..]).unwrap();
        peer.process_new_packets().unwrap();
        buf.clear();
        peer.write_tls(&mut buf).unwrap();
        conn.read_tls(&mut &buf[..]).unwrap();
        conn.process_new_packets().unwrap();
        if !peer.is_handshaking() && !conn.is_handshaking() {
          break;
        }
      }
      assert!(!peer.is_handshaking() && !conn.is_handshaking());
      assert_eq!(peer.peer_certificates().unwrap(), key.cert);
      assert_eq!(conn.alpn_protocol(), Some(b"h2".as_slice()));
      assert_eq!(
        conn.negotiated_key_exchange_group().unwrap().name(),
        rustls::NamedGroup::X25519MLKEM768
      );
    }
  }
}
