#nullable enable
using System;
using System.Threading.Tasks;
using NUnit.Framework;
using OpenRoIS.Sdk.Transport;

namespace OpenRoIS.Sdk.Core.Tests
{

  /// <summary>
  /// The bearer token of a gateway that authenticates (OpenRoIS extension).
  /// </summary>
  /// <remarks>
  /// The gateway checks the token on the HTTP upgrade, so a
  /// <see cref="TestServer"/> stands in for it: it reads the handshake and
  /// refuses one without the token with HTTP 401.
  /// </remarks>
  public sealed class AuthenticationTests
  {
    private const string Token = "orois_test-token-1";

    private static TestServer Gateway()
    {
      return TestServer.Guarded(Token, async peer =>
      {
        await foreach (var request in peer.Requests())
        {
          await peer.SendAsync(Wire.Reply(request));
        }
      });
    }

    /// <summary>Run with OPENROIS_TOKEN set to a value, or unset by null.</summary>
    private static async Task WithTokenVariable(string? value, Func<Task> body)
    {
      var before = Environment.GetEnvironmentVariable(RoISClient.TokenVariable);
      Environment.SetEnvironmentVariable(RoISClient.TokenVariable, value);
      try
      {
        await body();
      }
      finally
      {
        Environment.SetEnvironmentVariable(RoISClient.TokenVariable, before);
      }
    }

    /// <summary>Every message of an exception and of those inside it.</summary>
    private static string Messages(Exception error)
    {
      var text = error.ToString();
      for (var inner = error.InnerException; inner != null; inner = inner.InnerException)
      {
        text += "\n" + inner;
      }
      return text;
    }

    [Test]
    public async Task ATokenGoesOutAsABearerHeader()
    {
      await using var server = Gateway();
      var transport = new WebSocketTransport();

      await transport.ConnectAsync(server.Url, Token);

      Assert.That(transport.State, Is.EqualTo(TransportState.Connected));
      Assert.That(
          TestServer.Header(server.Handshakes[0], "Authorization"),
          Is.EqualTo(new[] { "Bearer " + Token }));
      await transport.CloseAsync();
    }

    [Test]
    public async Task NoTokenSendsNoAuthorizationHeader()
    {
      await using var server = TestServer.Deaf();
      var transport = new WebSocketTransport { CloseTimeout = TimeSpan.FromMilliseconds(50) };

      await transport.ConnectAsync(server.Url);

      Assert.That(TestServer.Header(server.Handshakes[0], "Authorization"), Is.Empty);
      await transport.CloseAsync();
    }

    [Test]
    public async Task AnEmptyTokenSendsNoAuthorizationHeader()
    {
      await using var server = TestServer.Deaf();
      var transport = new WebSocketTransport { CloseTimeout = TimeSpan.FromMilliseconds(50) };

      await transport.ConnectAsync(server.Url, "");

      Assert.That(TestServer.Header(server.Handshakes[0], "Authorization"), Is.Empty);
      await transport.CloseAsync();
    }

    [Test]
    public async Task ARefusedTokenFailsWith401AndIsNeverQuoted()
    {
      const string Wrong = "orois_wrong-token-2";
      await using var server = Gateway();
      var transport = new WebSocketTransport();

      var error = await Expect.Throws<RoISConnectionException>(
          transport.ConnectAsync(server.Url, Wrong), "401");

      Assert.That(Messages(error), Does.Not.Contain(Wrong));
      Assert.That(error.Url, Is.EqualTo(server.Url));
      Assert.That(transport.State, Is.EqualTo(TransportState.Disconnected));
    }

    [Test]
    public async Task ATokenAHeaderCannotCarryIsRefusedBeforeConnecting()
    {
      const string Broken = "orois_line\r\nX-Injected: 1";
      await using var server = Gateway();
      var transport = new WebSocketTransport();

      var error = await Expect.Throws<ArgumentException>(
          transport.ConnectAsync(server.Url, Broken));

      Assert.That(Messages(error), Does.Not.Contain("orois_line"));
      Assert.That(transport.State, Is.EqualTo(TransportState.Disconnected));
      Assert.That(server.Handshakes, Is.Empty);
    }

    [Test]
    public async Task ConnectAsyncPassesOnTheToken()
    {
      await using var server = Gateway();

      await WithTokenVariable(null, async () =>
      {
        await using var client = await RoISClient.ConnectAsync(server.Url, token: Token);

        Assert.That(client.Transport.State, Is.EqualTo(TransportState.Connected));
      });
    }

    [Test]
    public async Task ConnectAsyncReadsTheTokenFromTheEnvironment()
    {
      await using var server = Gateway();

      await WithTokenVariable(Token, async () =>
      {
        await using var client = await RoISClient.ConnectAsync(server.Url);

        Assert.That(client.Transport.State, Is.EqualTo(TransportState.Connected));
      });
    }

    [Test]
    public async Task AGivenTokenWinsOverTheEnvironment()
    {
      await using var server = Gateway();

      await WithTokenVariable("orois_other-token-3", async () =>
      {
        await using var client = await RoISClient.ConnectAsync(server.Url, token: Token);
      });

      Assert.That(
          TestServer.Header(server.Handshakes[0], "Authorization"),
          Is.EqualTo(new[] { "Bearer " + Token }));
    }

    [Test]
    public async Task ConnectAsyncWithoutATokenIsRefused()
    {
      await using var server = Gateway();

      await WithTokenVariable(null, async () =>
      {
        await Expect.Throws<RoISConnectionException>(RoISClient.ConnectAsync(server.Url), "401");
      });
    }
  }

}  // namespace OpenRoIS.Sdk.Core.Tests
